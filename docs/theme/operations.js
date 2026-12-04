(() => {
    const main = document.querySelector("#content > main");
    const menuTitle = document.querySelector(".menu-title");
    const sidebarToggle = document.querySelector("#sidebar-toggle");
    const sidebar = document.querySelector("#sidebar");
    const themeToggle = document.querySelector("#theme-toggle");
    const searchToggle = document.querySelector("#search-toggle");

    if (main) {
        main.id = "main-content";
        main.tabIndex = -1;

        const skipLink = document.createElement("a");
        skipLink.className = "skip-link";
        skipLink.href = "#main-content";
        skipLink.textContent = "Skip to content";
        document.body.prepend(skipLink);
    }

    if (menuTitle && themeToggle && searchToggle) {
        const home = document.createElement("a");
        home.className = menuTitle.className;
        home.href = path_to_root + "index.html";
        home.textContent = menuTitle.textContent;
        menuTitle.remove();
        themeToggle.before(home, searchToggle);
    }

    if (sidebarToggle && sidebar) {
        sidebarToggle.setAttribute("role", "button");
        sidebarToggle.tabIndex = 0;
        sidebarToggle.addEventListener("keydown", (event) => {
            if (event.key !== "Enter" && event.key !== " ") return;
            event.preventDefault();
            sidebarToggle.click();
            if (sidebarToggle.getAttribute("aria-expanded") === "true") {
                (sidebar.querySelector("a.active") ?? sidebar.querySelector("a"))?.focus();
            }
        });
        sidebar.addEventListener("keydown", (event) => {
            if (event.key !== "Escape") return;
            sidebarToggle.click();
            sidebarToggle.focus();
        });
        sidebar.querySelector("a.active")?.setAttribute("aria-current", "page");
    }

    const title = main?.querySelector(":scope > h1");
    const headings = main?.querySelectorAll(":scope > h2[id]");
    const printPage = location.pathname.endsWith("/print.html");
    const motion = matchMedia("(prefers-reduced-motion: no-preference)");
    const schematicPaths = ".schematic-flow, .schematic-cycle";

    if (main && !printPage) {
        for (const schematic of main.querySelectorAll(".schematic")) {
            const controls = schematic.querySelector("[data-diagram-controls]");
            const play = schematic.querySelector("[data-diagram-play]");
            if (!play) continue;
            const flows = Array.from(schematic.querySelectorAll(schematicPaths));

            function replay() {
                const flow = flows.find((path) => !path.closest("[hidden]"));
                if (!flow || !motion.matches) return;
                flow.classList.remove("diagram-in-view");
                // Flush the removed animation before applying it again.
                void flow.offsetWidth;
                flow.classList.add("diagram-in-view");
            }

            if (controls) {
                const panels = schematic.querySelectorAll("[data-diagram-panel]");
                const showSelectedPanel = () => {
                    const selected = controls.querySelector("input:checked").value;
                    for (const panel of panels) {
                        panel.hidden = panel.dataset.diagramPanel !== selected;
                    }
                };
                showSelectedPanel();
                controls.hidden = false;
                controls.addEventListener("keydown", (event) => {
                    // Let native radio navigation handle these keys before mdBook sees them.
                    if (event.key === "ArrowLeft" || event.key === "ArrowRight") event.stopPropagation();
                });
                controls.addEventListener("change", () => {
                    showSelectedPanel();
                    replay();
                });
            }

            play.hidden = false;
            play.addEventListener("click", replay);
        }
    }

    const diagrams = main?.querySelectorAll(`${schematicPaths}, .system-flow, .diagram-scroll:not(.diagram-scroll--detailed)`);
    if (!printPage && diagrams?.length && "IntersectionObserver" in window && motion.matches) {
        const visibleFraction = 0.35;
        const observer = new IntersectionObserver((entries) => {
            for (const { target, intersectionRatio } of entries) {
                if (intersectionRatio < visibleFraction) continue;
                target.classList.add("diagram-in-view");
                observer.unobserve(target);
            }
        }, { threshold: visibleFraction });
        diagrams.forEach((diagram) => observer.observe(diagram));
    }

    if (title && headings.length > 2 && !printPage) {
        const outline = document.createElement("details");
        outline.className = "chapter-outline";
        const summary = document.createElement("summary");
        summary.textContent = "On this page";
        const list = document.createElement("ul");

        for (const heading of headings) {
            const item = document.createElement("li");
            const link = document.createElement("a");
            link.href = "#" + encodeURIComponent(heading.id);
            link.textContent = heading.textContent.trim();
            item.append(link);
            list.append(item);
        }

        outline.append(summary, list);
        outline.open = matchMedia("(min-width: 48rem)").matches;
        headings[0].before(outline);
    }

    const chapterLinks = Array.from(sidebar?.querySelectorAll("a[href]") ?? []);
    document.querySelectorAll(".nav-wrapper a[href]").forEach((link) => {
        const chapter = chapterLinks.find((entry) => entry.pathname === link.pathname);
        if (!chapter) return;
        const direction = link.rel === "prev" ? "Previous chapter" : "Next chapter";
        link.textContent = chapter.textContent.trim();
        link.setAttribute("aria-label", direction + ", " + link.textContent);
    });
})();
