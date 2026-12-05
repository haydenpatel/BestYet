// Pages are loaded by htmx (set up in base.html). This adds the feedback needed where there is no
// browser UI (an installed app) and the handling htmx leaves to the page. Without scripting, or
// without htmx, links load whole pages and none of this applies.
(function () {
  var SHOW_AFTER = 300; // quicker pages get no progress bar
  var root = document.documentElement;
  var request; // the XMLHttpRequest being waited for
  var chosen, timer;
  var leaving; // set while a tapped Reload waits to be painted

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

  function failed(event) {
    resetDropdown();
    // _switcher.js hides what holds the chips on the way to the remembered athlete
    document.querySelectorAll(".switcher").forEach(function (switcher) {
      switcher.parentElement.style.visibility = "";
    });
    // A form keeps what was typed: sending it again is the retry. If it did reach Grist, a new
    // meet sent again is refused as a duplicate, an edit or a delete sent again changes nothing
    // more, and a new result sent again is added twice.
    if (sending(event.detail)) {
      warn("Could not save. Check the connection and try again.");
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
    if (event.detail.xhr !== request) return;
    done();
    if (event.detail.xhr.status) announce(document.title); // a new page, for screen readers
  });

  // No answer at all, or none within htmx's timeout.
  document.addEventListener("htmx:sendError", failed);
  document.addEventListener("htmx:timeout", failed);

  // Error pages are swapped in like any other. A response that is not one of the app's pages has
  // nothing to swap in, so the browser loads it; for a form, that would lose what was typed, so it
  // counts as a failed send.
  document.addEventListener("htmx:beforeSwap", function (event) {
    if (event.detail.serverResponse.indexOf('id="page"') === -1) {
      event.detail.shouldSwap = false;
      if (sending(event.detail)) failed(event);
      else location.assign(event.detail.pathInfo.finalRequestPath);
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
  });

  // An opened "Delete result" (result_form.html) brings its button into view, clear of the tabs.
  document.addEventListener(
    "toggle",
    function (event) {
      if (!event.target.matches || !event.target.matches(".delete[open]")) return;
      event.target.querySelector("button").scrollIntoView({ block: "nearest" });
    },
    true
  );

  // Back from another site can restore the page as it was left.
  window.addEventListener("pageshow", function (event) {
    if (!event.persisted) return;
    done();
    warn("");
    resetDropdown();
  });
})();
