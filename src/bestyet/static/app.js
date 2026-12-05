// Pages are loaded by htmx (set up in base.html). This adds the feedback needed where there is no
// browser UI (an installed app) and the handling htmx leaves to the page. Without scripting, or
// without htmx, links load whole pages and none of this applies.
(function () {
  var SHOW_AFTER = 300; // quicker pages get no progress bar
  var root = document.documentElement;
  var request; // the XMLHttpRequest being waited for
  var chosen, timer;
  var leaving; // set while a tapped Reload waits to be painted

  // Each history entry htmx makes notes the page behind it (`back`) and how far it is scrolled
  // (`scroll`). The notes live in the entry's state, which outlasts the reload on Back and Forward
  // (below). htmx overwrites an entry's state when it leaves or replaces it, so a copy is kept here
  // to write back.
  var notes = Object.assign({}, history.state);
  var pending; // the notes for the entry htmx is about to make
  function note(values) {
    notes = values;
    history.replaceState(Object.assign({ htmx: true }, values), "");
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
      note({ back: notes.back, scroll: window.scrollY });
    }, 200);
  });

  // Set while going up to the page behind by Back (a [data-up] link, below): the timer that loads
  // it instead if Back goes nowhere. Back to an entry of this page stops it at once (popstate),
  // and a page that is left does not keep it, in case it is shown again.
  var goingUp;
  function stopGoingUp() {
    clearTimeout(goingUp);
    goingUp = null;
  }
  window.addEventListener("pagehide", stopGoingUp);

  // Back and Forward between the app's pages load the page again, as htmx would here, but without
  // htmx first overwriting the state of the entry gone to. Its handler is set up when the page has
  // loaded, so after this one.
  window.addEventListener("popstate", function (event) {
    clearTimeout(scrolled); // its scroll belongs to the page left
    if (!event.state || !event.state.htmx) return stopGoingUp();
    clearTimeout(goingUp); // still set, so taps wait for the reload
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
  // by loading `path` as a whole page, for use without browser UI.
  function warn(text, path) {
    var notice = document.querySelector("[data-load-failed]");
    notice.querySelector("p").textContent = text;
    var link = notice.querySelector("a");
    if (path) link.href = path;
    showReloading(link, false);
    leaving = null; // a reload still waiting is dropped
    notice.hidden = !text;
  }

  // No longer waiting: the bar, the dimming and the highlight go.
  function done() {
    clearTimeout(timer);
    root.classList.remove("loading");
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

  function failed(event) {
    resetDropdown();
    // _switcher.js hides it on the way to the remembered athlete
    document.querySelector("main").style.visibility = "";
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
      } else if (root.classList.contains("loading") && controlFor(control) !== chosen) {
        event.preventDefault(); // dimmed: also for the keyboard
        event.stopImmediatePropagation();
      } else if (control.matches("[data-up]") && !event.metaKey && !event.ctrlKey) {
        // Up to the page behind: the same as Back. Otherwise htmx loads it in place of this one
        // (hx-replace-url), so Back from there never returns here. So does a note left from an
        // earlier visit, after which Back goes nowhere.
        if (goingUp) {
          event.preventDefault(); // a second tap would go on past it
          event.stopImmediatePropagation();
        } else if (notes.back === control.getAttribute("href")) {
          event.preventDefault();
          event.stopImmediatePropagation();
          goingUp = setTimeout(function () {
            goingUp = null;
            notes.back = null; // not known after all: the click loads the page in this one's place
            control.click();
          }, 500);
          history.back();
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

  document.addEventListener("htmx:beforeRequest", function (event) {
    done();
    warn("");
    request = event.detail.xhr;
    // Loading the page already shown only refreshes it.
    if (event.detail.pathInfo.finalRequestPath === location.pathname + location.search) return;
    chosen = controlFor(event.detail.elt);
    chosen.classList.add("chosen");
    chosen.parentElement.classList.add("choosing");
    timer = setTimeout(function () {
      root.classList.add("loading");
      announce("Loading");
    }, SHOW_AFTER);
  });

  document.addEventListener("htmx:afterRequest", function (event) {
    if (event.detail.xhr !== request) return;
    done();
    if (event.detail.xhr.status) announce(document.title); // a new page, for screen readers
  });

  // No answer at all, or none within htmx's timeout.
  document.addEventListener("htmx:sendError", failed);
  document.addEventListener("htmx:timeout", failed);

  // Error pages are swapped in like any other. A response that is not one of the app's pages has
  // nothing to swap in, so the browser loads it.
  document.addEventListener("htmx:beforeSwap", function (event) {
    if (event.detail.serverResponse.indexOf('id="page"') === -1) {
      event.detail.shouldSwap = false;
      location.assign(event.detail.pathInfo.finalRequestPath);
    }
  });

  // No new history entry for loading the page already shown, nor for the first athlete chosen:
  // going Back to "nobody chosen" would only go on to the remembered athlete again.
  document.addEventListener("htmx:beforeHistoryUpdate", function (event) {
    var path = event.detail.history.path;
    var first = !location.search && path.indexOf(location.pathname + "?athlete=") === 0;
    if (first || path === location.pathname + location.search) {
      event.detail.history.type = "replace";
    }
    // A replaced entry keeps the page behind it. One left behind keeps how far it was scrolled.
    if (event.detail.history.type === "replace") {
      pending = { back: notes.back };
    } else {
      note({ back: notes.back, scroll: window.scrollY });
      pending = { back: location.pathname + location.search };
    }
  });

  function notePending() {
    note(pending);
  }
  document.addEventListener("htmx:pushedIntoHistory", notePending);
  document.addEventListener("htmx:replacedInHistory", notePending);

  // Back from another site can restore the page as it was left.
  window.addEventListener("pageshow", function (event) {
    if (!event.persisted) return;
    done();
    warn("");
    resetDropdown();
  });
})();
