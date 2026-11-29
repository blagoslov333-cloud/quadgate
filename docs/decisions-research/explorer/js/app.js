(function (AET) {
  "use strict";

  var VALID_LENSES = ["intuitive", "balanced", "rigorous"];
  var state = {
    lens: "balanced",
    reducedMotion: false,
    drawerOpen: false
  };

  function isMobileDrawerMode() {
    return window.matchMedia && window.matchMedia("(max-width: 960px)").matches;
  }

  function updateLensButtons(lensMode) {
    var switcher = document.getElementById("lens-switcher");
    if (!switcher) return;
    var buttons = switcher.querySelectorAll("button[data-lens]");
    for (var i = 0; i < buttons.length; i += 1) {
      var btn = buttons[i];
      var isActive = btn.getAttribute("data-lens") === lensMode;
      btn.setAttribute("aria-pressed", isActive ? "true" : "false");
      if (isActive) {
        btn.classList.add("is-active");
      } else {
        btn.classList.remove("is-active");
      }
    }
  }

  function setLens(lensMode) {
    var nextLens = VALID_LENSES.indexOf(lensMode) !== -1 ? lensMode : "balanced";
    state.lens = nextLens;
    document.documentElement.dataset.lens = nextLens;
    updateLensButtons(nextLens);

    if (AET.render && typeof AET.render.renderAllSections === "function") {
      AET.render.renderAllSections(nextLens);
    }
    if (AET.simulators && typeof AET.simulators.syncSimulatorLens === "function") {
      AET.simulators.syncSimulatorLens(nextLens);
    }
  }

  function updateMotionButton(isReduced) {
    var toggleBtn = document.getElementById("reduced-motion-toggle");
    if (!toggleBtn) return;
    toggleBtn.setAttribute("aria-pressed", isReduced ? "true" : "false");
    var labelEl = toggleBtn.querySelector(".motion-label");
    if (labelEl) {
      labelEl.textContent = isReduced ? "Motion: Reduced" : "Motion: Full";
    }
  }

  function setReducedMotion(isReduced) {
    state.reducedMotion = Boolean(isReduced);
    document.documentElement.dataset.reducedMotion = state.reducedMotion ? "true" : "false";
    updateMotionButton(state.reducedMotion);

    if (AET.viz3d && typeof AET.viz3d.setReducedMotion === "function") {
      AET.viz3d.setReducedMotion(state.reducedMotion);
    }
  }

  function syncTopbarHeightVar() {
    var topbar = document.querySelector(".topbar");
    if (topbar && document.documentElement) {
      var h = Math.ceil(topbar.getBoundingClientRect().height);
      if (h > 0) {
        document.documentElement.style.setProperty("--topbar-actual-h", h + "px");
      }
    }
  }

  function setDrawerOpen(open, restoreFocus) {
    syncTopbarHeightVar();
    var sidebar = document.getElementById("sidebar-nav");
    var toggleBtn = document.getElementById("nav-drawer-toggle");
    var backdrop = document.getElementById("nav-backdrop");

    state.drawerOpen = Boolean(open);

    if (sidebar) {
      if (state.drawerOpen) {
        sidebar.classList.add("is-open");
      } else {
        sidebar.classList.remove("is-open");
      }
    }

    if (toggleBtn) {
      toggleBtn.setAttribute("aria-expanded", state.drawerOpen ? "true" : "false");
      if (!state.drawerOpen && restoreFocus) {
        toggleBtn.focus();
      }
    }

    if (backdrop) {
      backdrop.hidden = !state.drawerOpen;
    }
  }

  function setActiveTocLink(sectionId) {
    var sidebar = document.getElementById("sidebar-nav");
    if (!sidebar || !sectionId) return;
    var links = sidebar.querySelectorAll("a.toc-link[href]");
    var targetHash = "#" + sectionId;
    for (var i = 0; i < links.length; i += 1) {
      var link = links[i];
      var match = link.getAttribute("href") === targetHash;
      if (match) {
        link.classList.add("is-active");
        link.setAttribute("aria-current", "location");
      } else {
        link.classList.remove("is-active");
        link.removeAttribute("aria-current");
      }
    }
  }

  function initScrollSpy() {
    var sections = document.querySelectorAll("main section[id]");
    if (!sections.length) return;

    if (!("IntersectionObserver" in window)) {
      setActiveTocLink(sections[0].id);
      return;
    }

    var visibleMap = {};
    var observer = new IntersectionObserver(
      function (entries) {
        for (var i = 0; i < entries.length; i += 1) {
          var entry = entries[i];
          visibleMap[entry.target.id] = entry.isIntersecting ? entry.intersectionRatio : 0;
        }

        var bestId = null;
        var bestTop = Infinity;
        for (var j = 0; j < sections.length; j += 1) {
          var sec = sections[j];
          var rect = sec.getBoundingClientRect();
          if (visibleMap[sec.id] > 0) {
            var dist = Math.abs(rect.top - 96);
            if (dist < bestTop) {
              bestTop = dist;
              bestId = sec.id;
            }
          }
        }

        if (bestId) {
          setActiveTocLink(bestId);
        }
      },
      {
        rootMargin: "-84px 0px -55% 0px",
        threshold: [0.05, 0.25, 0.5]
      }
    );

    for (var k = 0; k < sections.length; k += 1) {
      observer.observe(sections[k]);
    }
  }

  function wireControls() {
    var switcher = document.getElementById("lens-switcher");
    if (switcher) {
      switcher.addEventListener("click", function (event) {
        var btn = event.target.closest("button[data-lens]");
        if (!btn) return;
        setLens(btn.getAttribute("data-lens"));
      });
    }

    var motionBtn = document.getElementById("reduced-motion-toggle");
    if (motionBtn) {
      motionBtn.addEventListener("click", function () {
        setReducedMotion(!state.reducedMotion);
      });
    }

    var drawerBtn = document.getElementById("nav-drawer-toggle");
    if (drawerBtn) {
      drawerBtn.addEventListener("click", function () {
        setDrawerOpen(!state.drawerOpen, false);
      });
    }

    var backdrop = document.getElementById("nav-backdrop");
    if (backdrop) {
      backdrop.addEventListener("click", function () {
        setDrawerOpen(false, true);
      });
    }

    var sidebar = document.getElementById("sidebar-nav");
    if (sidebar) {
      sidebar.addEventListener("click", function (event) {
        var link = event.target.closest("a.toc-link[href]");
        if (!link) return;
        var href = link.getAttribute("href");
        if (href && href.charAt(0) === "#") {
          setActiveTocLink(href.slice(1));
        }
        if (state.drawerOpen || isMobileDrawerMode()) {
          setDrawerOpen(false, false);
        }
      });
    }

    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && state.drawerOpen) {
        setDrawerOpen(false, true);
      }
    });

    window.addEventListener("resize", function () {
      syncTopbarHeightVar();
      if (!isMobileDrawerMode() && state.drawerOpen) {
        setDrawerOpen(false, false);
      }
    });
  }

  function boot() {
    syncTopbarHeightVar();
    var prefersReduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    state.reducedMotion = Boolean(prefersReduced);
    document.documentElement.dataset.reducedMotion = state.reducedMotion ? "true" : "false";
    updateMotionButton(state.reducedMotion);

    state.lens = "balanced";
    document.documentElement.dataset.lens = state.lens;
    updateLensButtons(state.lens);

    if (AET.render && typeof AET.render.renderAllSections === "function") {
      AET.render.renderAllSections(state.lens);
    }
    if (AET.simulators && typeof AET.simulators.initAllSimulators === "function") {
      AET.simulators.initAllSimulators();
    }
    if (AET.simulators && typeof AET.simulators.syncSimulatorLens === "function") {
      AET.simulators.syncSimulatorLens(state.lens);
    }
    if (AET.viz3d && typeof AET.viz3d.initAll3D === "function") {
      AET.viz3d.initAll3D();
    }
    if (AET.viz3d && typeof AET.viz3d.setReducedMotion === "function") {
      AET.viz3d.setReducedMotion(state.reducedMotion);
    }

    wireControls();
    initScrollSpy();
  }

  AET.app = {
    setLens: setLens,
    setReducedMotion: setReducedMotion,
    getState: function () {
      return {
        lens: state.lens,
        reducedMotion: state.reducedMotion,
        drawerOpen: state.drawerOpen
      };
    }
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})(window.AET = window.AET || {});
