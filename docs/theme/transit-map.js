// Select a station on a route map to show what it does.
document.querySelectorAll(".transit-map").forEach((figure) => {
    if (location.pathname.endsWith("/print.html")) return;

    const stations = figure.querySelectorAll(".metro-station");
    const stops = figure.querySelectorAll(".metro-guide-stops > div");
    const hint = document.createElement("p");
    hint.className = "metro-guide-hint";
    hint.textContent = "Select a station to see what it does.";
    figure.querySelector(".metro-guide").prepend(hint);
    const status = document.createElement("span");
    status.className = "sr-only";
    status.setAttribute("role", "status");
    figure.append(status);

    function select(station, announce) {
        const id = station.getAttribute("href").slice(1);
        for (const stop of stops) stop.toggleAttribute("data-selected", stop.id === id);
        for (const link of stations) {
            if (link === station) link.setAttribute("aria-current", "true");
            else link.removeAttribute("aria-current");
        }
        hint.hidden = true;
        if (!announce) return;
        const note = figure.querySelector(".metro-guide-stops > [data-selected]");
        status.textContent = note.querySelector("dt").textContent + ". " + note.querySelector("dd").textContent;
    }

    for (const station of stations) {
        station.addEventListener("click", (event) => {
            if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
            event.preventDefault();
            select(station, true);
        });
    }

    figure.dataset.ready = "";
    const initial = Array.from(stations).find((station) => station.getAttribute("href") === location.hash);
    if (initial) select(initial, false);
});
