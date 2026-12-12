// Pages are loaded by htmx (set up in base.html). This adds the feedback needed where there is no
// browser UI (an installed app) and the handling htmx leaves to the page. Without scripting, or
// without htmx, links load whole pages and none of this applies.
(function () {
  var SHOW_AFTER = 300; // quicker pages get no progress bar
  var root = document.documentElement;
  var request; // the XMLHttpRequest being waited for
  var chosen, timer;
  var leaving; // set while a tapped Reload waits to be painted

  // Each history entry htmx makes notes the pages behind it, nearest first (`behind`, as far back
  // as entries made by htmx go), and how far it is scrolled (`scroll`). The notes live in the
  // entry's state, which outlasts the reload on Back and Forward (below). htmx overwrites an
  // entry's state when it leaves or replaces it, so a copy is kept here to write back.
  var MOST_BEHIND = 50; // as many entries as a browser keeps
  var notes = Object.assign({}, history.state);
  var pending; // the notes for the entry htmx is about to make
  function note(values) {
    notes = values;
    history.replaceState(Object.assign({ htmx: true }, values), "");
  }
  function behind() {
    return notes.behind || [];
  }

  // How many steps back the nearest entry for `path` is, if it is still there; else 0. Not after a
  // relaunch, say, when the notes outlast the entries.
  function stepsBackTo(path) {
    var steps = behind().indexOf(path) + 1;
    return steps && history.length > steps ? steps : 0;
  }

  // Back or Forward to a page loaded by htmx puts it where it was scrolled (the reload below hands
  // the entry over with the browser's own scrolling turned off). Anything else keeps the browser's.
  if (history.scrollRestoration === "manual") {
    if (typeof notes.scroll === "number") window.scrollTo(0, notes.scroll);
    // Not before the page has loaded: the browser scrolls it then, if it is left on.
    window.addEventListener("load", function () {
      setTimeout(function () {
        history.scrollRestoration = "auto";
      }, 0);
    });
  }
  // Kept up to date while the page is shown: once Back or Forward fires, the entry is gone from.
  var scrolled;
  window.addEventListener("scroll", function () {
    clearTimeout(scrolled);
    scrolled = setTimeout(function () {
      note({ behind: notes.behind, scroll: window.scrollY });
    }, 200);
  });

  // Set while going back to the page behind (a [data-up] link or a saved edit, below), until a
  // page is shown or left.
  var goingUp = false;
  function stopGoingUp() {
    goingUp = false;
  }
  window.addEventListener("pagehide", stopGoingUp);
  document.addEventListener("htmx:afterSettle", stopGoingUp);

  // Back and Forward between the app's pages load the page again, as htmx would here, but without
  // htmx first overwriting the state of the entry gone to. Its handler is set up when the page has
  // loaded, so after this one.
  window.addEventListener("popstate", function (event) {
    clearTimeout(scrolled); // its scroll belongs to the page left
    stopGoingUp();
    notes = Object.assign({}, event.state); // the entry gone to: a tap before the reload goes by it
    if (!event.state || !event.state.htmx) return;
    event.stopImmediatePropagation();
    history.scrollRestoration = "manual"; // for the entry gone to, until the reload restores it
    location.reload();
  });

  function announce(text) {
    document.querySelector("[data-loading-status]").textContent = text;
  }

  function showReloading(link, on) {
    link.textContent = on ? "Reloading…" : "Reload";
    link.classList.toggle("reloading", on);
  }

  // A message over the foot of the page, taken away again by an empty text. Its Reload link retries
  // by loading `path` as a whole page, for use without browser UI; with no path it is hidden.
  function warn(text, path) {
    var notice = document.querySelector("[data-load-failed]");
    notice.querySelector("p").textContent = text;
    var link = notice.querySelector("a");
    if (path) link.href = path;
    link.hidden = !path;
    showReloading(link, false);
    leaving = null; // a reload still waiting is dropped
    notice.hidden = !text;
  }

  // No longer waiting: the bar, the dimming and the highlight go.
  function done() {
    clearTimeout(timer);
    root.classList.remove("loading", "saving");
    announce("");
    if (chosen) {
      chosen.classList.remove("chosen");
      chosen.parentElement.classList.remove("choosing");
    }
    chosen = request = null;
  }

  // For a page that was not replaced: the dropdown goes back to the athlete it shows.
  function resetDropdown() {
    document.querySelectorAll(".pick option").forEach(function (option) {
      if (option.defaultSelected) option.selected = true;
    });
  }

  function sending(detail) {
    return detail.requestConfig.verb !== "get";
  }

  // A form with a place of its own for a failed save (Add result) shows it there, above the form.
  function saveFailedSlot(detail) {
    // The form that was sent: in a response's event, `elt` is the page's target, not the form.
    var sender = (detail.requestConfig && detail.requestConfig.elt) || detail.elt;
    var form = sender.closest && sender.closest("form");
    var panel = form && form.closest("[data-add-panel]");
    return panel && panel.querySelector("[data-save-failed]");
  }

  // `refused`: the server took nothing of a sent form, as it cannot use the Grist document.
  var REFUSED = "Not saved: BestYet can't use the Grist document right now. Try again in a minute.";
  function failed(event, refused) {
    resetDropdown();
    // _switcher.js hides what holds the chips on the way to the remembered athlete
    document.querySelectorAll(".switcher").forEach(function (switcher) {
      switcher.parentElement.style.visibility = "";
    });
    // A form keeps what was typed: sending it again is the retry. If it did reach Grist, a new
    // meet sent again is refused as a duplicate, an edit or a delete sent again changes nothing
    // more, and a new result sent again is added twice.
    if (sending(event.detail)) {
      var slot = saveFailedSlot(event.detail);
      if (slot) {
        slot.textContent = slot.dataset.saveFailed; // the server's own wording
        if (refused) slot.textContent = REFUSED;
        slot.hidden = false;
        slot.scrollIntoView({ block: "nearest" }); // the panel scrolls: Save may have hidden it
        return;
      }
      if (refused) warn(REFUSED);
      else warn("Could not save. Check the connection and try again.");
      return;
    }
    warn(
      "Could not load the page. Check the connection and try again.",
      event.detail.pathInfo.finalRequestPath
    );
  }

  // What shows a choice: the link, or the dropdown standing in for the chips.
  function controlFor(element) {
    var switcher = element.closest(".switcher.collapsed");
    return switcher ? switcher.querySelector(".pick") : element;
  }

  // Capturing, to come before htmx's own listeners.
  document.addEventListener(
    "click",
    function (event) {
      var control = event.target.closest("a[href], .pick");
      if (!control) return;
      if (event.shiftKey || event.altKey) {
        event.stopImmediatePropagation(); // for the browser: htmx leaves only Ctrl and Cmd to it
      } else if (
        (root.classList.contains("loading") || root.classList.contains("saving")) &&
        controlFor(control) !== chosen
      ) {
        event.preventDefault(); // dimmed: also for the keyboard
        event.stopImmediatePropagation();
      } else if (control.matches("[data-up]") && !event.metaKey && !event.ctrlKey) {
        // Up to the page the link leads to (Meets, or the meet a form was opened from): back to
        // its nearest entry, however far behind, as Back would go. Otherwise htmx loads it in
        // place of this one (hx-replace-url), so Back from there never returns here.
        var steps = stepsBackTo(control.getAttribute("href"));
        if (goingUp) {
          event.preventDefault(); // a second tap would go on past it
          event.stopImmediatePropagation();
        } else if (steps) {
          event.preventDefault();
          event.stopImmediatePropagation();
          goingUp = true;
          history.go(-steps);
        }
      }
    },
    true
  );

  // iPhone Safari stops painting once a full page load starts, so a tapped Reload is shown first
  // and the page loaded after a frame. The link keeps working, in case that load fails or hangs.
  document.querySelector("[data-load-failed] a").addEventListener("click", function (event) {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return; // for the browser
    event.preventDefault();
    if (leaving) return;
    var link = event.currentTarget;
    var mine = (leaving = {});
    function go() {
      if (leaving !== mine) return;
      leaving = null;
      location.assign(link.href);
    }
    showReloading(link, true);
    requestAnimationFrame(function () {
      requestAnimationFrame(function () {
        setTimeout(go, 50);
      });
    });
    setTimeout(go, 250); // in case no frames are being drawn
  });

  // On an athlete's page the home tab means that page: going by way of "/" and its redirect to the
  // remembered athlete would leave the same page in the history twice.
  document.addEventListener("htmx:configRequest", function (event) {
    if (
      event.detail.elt.id === "tab-home" &&
      event.detail.path === location.pathname &&
      document.querySelector('#page .chips [aria-current="true"]')
    ) {
      event.detail.path = location.pathname + location.search;
    }
  });

  // Set while the Add result bar or its × is being followed: once the page is in, the panel slides
  // up and its event picker has the focus, or, closed, the bar has it. With nobody chosen yet the
  // athletes have the focus, and choosing one (the switcher does, for a remembered athlete) is part
  // of the same opening: it stays set until the picker has the focus.
  var toggling = false;
  var sliding = false; // the panel has yet to slide up
  // Set while Edit result's × or a save is being followed: the id of the row to give the focus
  // back to once the panel is closed (the bar, if that row is gone).
  var returning = null;

  document.addEventListener("htmx:beforeRequest", function (event) {
    done();
    warn("");
    document.querySelectorAll("[data-save-failed]").forEach(function (slot) {
      slot.hidden = true;
    });
    var elt = event.detail.elt;
    var back = elt.closest && elt.closest("[data-return]");
    returning = back ? back.dataset.return : null;
    if (elt.matches && elt.matches("[data-add-toggle]")) {
      toggling = sliding = true;
    } else if (!(toggling && elt.matches && elt.matches(".chip, .pick"))) {
      toggling = sliding = false;
    }
    // What was said about the last result is not said again, nor left beside a failure.
    if (sending(event.detail)) {
      document.querySelectorAll("[data-announce]").forEach(function (note) {
        note.remove();
      });
    }
    request = event.detail.xhr;
    var saving = sending(event.detail);
    // Loading the page already shown only refreshes it.
    var path = event.detail.pathInfo.finalRequestPath;
    if (!saving && path === location.pathname + location.search) return;
    chosen = controlFor(event.detail.elt);
    chosen.classList.add("chosen");
    chosen.parentElement.classList.add("choosing");
    // A form being sent: other controls are dimmed and ignore taps at once, so nothing leaves the
    // page with the save still running. The bar still waits.
    if (saving) root.classList.add("saving");
    timer = setTimeout(function () {
      root.classList.add("loading");
      announce(saving ? "Saving" : "Loading");
    }, SHOW_AFTER);
  });

  document.addEventListener("htmx:afterRequest", function (event) {
    // Before a whole page load (below), the bar and the dimming stay until the page is left.
    if (event.detail.xhr !== request || outOfDate) return;
    done();
    // A new page, for screen readers: what it says it did (a result added), else its title.
    var said = document.querySelector("#page [data-announce]");
    if (event.detail.xhr.status) announce(said ? said.textContent : document.title);
  });

  // No answer at all, or none within htmx's timeout.
  document.addEventListener("htmx:sendError", failed);
  document.addEventListener("htmx:timeout", failed);

  // After an update the server asks for a whole page load (HX-Redirect, assets.py). htmx would add
  // a history entry for it, so where it would not have added one, the page is loaded here instead.
  // The button of a form that was saved stays off until the page is left (keepIndicators).
  var outOfDate = false; // set once the server has asked
  document.addEventListener("htmx:beforeOnLoad", function (event) {
    var path = event.detail.xhr.getResponseHeader("HX-Redirect");
    if (!path) return;
    outOfDate = true;
    var back = sending(event.detail) && stepsBackTo(path) === 1; // as a saved form, below
    var elt = event.detail.requestConfig.elt;
    if (!back && !elt.closest('[hx-replace-url="true"]') && !samePlace(path)) return;
    event.preventDefault();
    event.detail.keepIndicators = true;
    if (back) {
      goingUp = true;
      history.back();
    } else {
      location.replace(path);
    }
  });

  // A saved form that opens the page behind it (an edit opened from its meet) goes back to that
  // entry, which loads again (popstate, above), rather than adding a second copy of it.
  // Error pages are swapped in like any other. A response that is not one of the app's pages has
  // nothing to swap in, so the browser loads it; for a form, that would lose what was typed, so it
  // counts as a failed send.
  document.addEventListener("htmx:beforeSwap", function (event) {
    var info = event.detail.pathInfo;
    if (
      sending(event.detail) &&
      event.detail.xhr.status === 200 &&
      info.responsePath !== info.finalRequestPath && // the form was saved: it was sent on
      stepsBackTo(info.responsePath) === 1 // the page right behind
    ) {
      event.detail.shouldSwap = false;
      goingUp = true;
      history.back();
      return;
    }
    // A form refused while the Grist document cannot be used keeps the page, so nothing typed is
    // lost. Only the refusal of the form itself says so, not a page loaded after a save.
    if (sending(event.detail) && event.detail.xhr.getResponseHeader("BestYet-Not-Saved")) {
      event.detail.shouldSwap = false;
      failed(event, true);
      return;
    }
    // Add result keeps the page as it is when Grist could not save, so nothing typed is lost.
    if (sending(event.detail) && event.detail.xhr.status === 502 && saveFailedSlot(event.detail)) {
      event.detail.shouldSwap = false;
      failed(event);
      return;
    }
    if (event.detail.serverResponse.indexOf('id="page"') === -1) {
      event.detail.shouldSwap = false;
      if (sending(event.detail)) failed(event);
      else location.assign(event.detail.pathInfo.finalRequestPath);
    }
  });

  // No new history entry for loading the page already shown, nor for the first athlete chosen:
  // going Back to "nobody chosen" would only go on to the remembered athlete again.
  function samePlace(path) {
    var first = !location.search && path.indexOf(location.pathname + "?athlete=") === 0;
    return first || path === location.pathname + location.search;
  }
  document.addEventListener("htmx:beforeHistoryUpdate", function (event) {
    if (samePlace(event.detail.history.path)) {
      event.detail.history.type = "replace";
    }
    // A replaced entry keeps the pages behind it. One left behind keeps how far it was scrolled,
    // and is behind the new one.
    if (event.detail.history.type === "replace") {
      pending = { behind: notes.behind };
    } else {
      note({ behind: notes.behind, scroll: window.scrollY });
      var trail = [location.pathname + location.search].concat(behind());
      pending = { behind: trail.slice(0, MOST_BEHIND) };
    }
  });

  function notePending() {
    note(pending);
  }
  document.addEventListener("htmx:pushedIntoHistory", notePending);
  document.addEventListener("htmx:replacedInHistory", notePending);

  // Choosing an athlete in the panel loads it again for them: what is typed goes across. Taken as
  // the new page arrives, so nothing typed while it was on the way is lost.
  var TYPED = ["event", "mark", "place"];
  var typed;
  document.addEventListener("htmx:beforeSwap", function (event) {
    var elt = event.detail.requestConfig.elt;
    var panel = elt.matches(".chip") && elt.closest("[data-add-panel]");
    typed = panel
      ? TYPED.map(function (id) {
          var field = panel.querySelector("#" + id);
          return field ? field.value : "";
        })
      : null;
  });
  document.addEventListener("htmx:afterSettle", function () {
    if (!typed) return;
    TYPED.forEach(function (id, i) {
      var field = document.getElementById(id);
      if (!field || !typed[i]) return;
      field.value = typed[i];
      field.dispatchEvent(new Event("change", { bubbles: true })); // the mark's hint follows
    });
    typed = null;
  });

  // Add result and Edit result. A page with the panel open (from the bar or a row, or after saving
  // an Add) moves the focus and shows the result just added, or being edited, in the room above
  // the panel. Closed, the focus goes to the row the panel was opened from, else the bar.
  function focusBack() {
    var back = (returning && document.getElementById(returning)) || document.getElementById("add-bar");
    returning = null;
    if (back) back.focus();
  }

  document.addEventListener("htmx:afterSettle", function () {
    var panel = document.querySelector("[data-add-panel]");
    if (toggling) {
      if (panel) {
        if (sliding) panel.classList.add("opening");
        sliding = false;
        // The event picker (Add), else the athlete dropdown (Edit), else (nobody chosen) the
        // athletes, else the ×.
        var nobody = panel.querySelector(".chips") && !panel.querySelector('.chips [aria-current="true"]');
        var first = [nobody ? null : "#event, #athlete", ".switcher.collapsed select", ".chips a", ".close"]
          .map(function (selector) {
            return selector && panel.querySelector(selector);
          })
          .filter(Boolean)[0];
        first.focus();
        toggling = !/^(event|athlete)$/.test(first.id); // else the athlete is yet to be chosen
      } else {
        toggling = false;
        focusBack();
      }
    } else if (returning && !panel) {
      focusBack(); // a saved or deleted result
    }
    if (panel) returning = null;
    var row = document.querySelector(".just-added, .editing");
    if (row && panel) {
      var room = panel.getBoundingClientRect().top;
      var box = row.getBoundingClientRect();
      if (box.bottom > room - 12) window.scrollBy(0, box.bottom - room + 12);
      else if (box.top < 12) window.scrollBy(0, box.top - 12);
    }
  });

  // Escape closes the panel, as its × does. Not from a dropdown, which Escape may only be closing
  // (the page cannot tell): that would drop what was typed.
  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape" || event.defaultPrevented) return;
    if (event.target.tagName === "SELECT") return;
    var close = document.querySelector("[data-add-panel] .close");
    if (close) close.click();
  });

  // The mark's hint follows the event chosen.
  document.addEventListener("change", function (event) {
    var select = event.target;
    if (!select.matches("select[data-hints]")) return;
    var hint = document.getElementById("mark-hint");
    var option = select.options[select.selectedIndex];
    if (hint && option) hint.textContent = option.dataset.hint;
  });

  // Delete (Edit result) asks first: "Delete" gives its place to a red "Delete this result?", a
  // plain submit button which this script leaves alone, and "Cancel", which swaps them back.
  // Without this script the form's fold-out asks instead, so the page only switches to the buttons
  // once it is here.
  function ready() {
    document.querySelectorAll(".delete-form").forEach(function (form) {
      form.classList.add("tap");
    });
  }
  ready();
  document.addEventListener("htmx:afterSettle", ready);
  document.addEventListener("click", function (event) {
    var button = event.target.closest("[data-delete-ask], [data-delete-cancel]");
    if (!button) return;
    var asking = button.hasAttribute("data-delete-ask");
    button.form.classList.toggle("armed", asking);
    // the button tapped is gone: the keyboard moves to the one that took its place
    button.form.querySelector(asking ? ".delete-confirm" : ".delete-tap").focus();
  });

  // Back from another site, or from a whole page load, can restore the page as it was left. One
  // from before an update is loaded again.
  window.addEventListener("pageshow", function (event) {
    if (!event.persisted) return;
    if (outOfDate) return location.reload();
    done();
    warn("");
    resetDropdown();
  });
})();
