document.querySelectorAll(".transit-map").forEach((figure) => {
    if (location.pathname.endsWith("/print.html")) return;

    const map = figure.querySelector(".metro-map");
    const routes = figure.querySelector(".metro-routes");
    const rails = map.querySelectorAll(".metro-rails use");
    const stations = map.querySelectorAll(".metro-station");
    const guide = figure.querySelector(".metro-guide");
    const toggle = guide.querySelector(".metro-guide-toggle");
    const stops = guide.querySelectorAll(".metro-guide-stops > div");
    const stationStatus = document.createElement("span");
    stationStatus.className = "sr-only";
    stationStatus.setAttribute("role", "status");
    figure.append(stationStatus);

    const play = figure.querySelector("[data-trace]");
    const motion = matchMedia("(prefers-reduced-motion: no-preference)");
    let selected;
    let tracks;
    let branches;
    let frame;

    function overlay(name) {
        const group = document.createElementNS(map.namespaceURI, "g");
        group.setAttribute("class", name);
        group.setAttribute("aria-hidden", "true");
        group.setAttribute("visibility", "hidden");
        return group;
    }

    const wake = overlay("metro-wake");
    map.querySelector(".metro-rails").after(wake);
    const trains = overlay("metro-train");
    map.append(trains);

    function stopTrain() {
        cancelAnimationFrame(frame);
        trains.replaceChildren();
        trains.setAttribute("visibility", "hidden");
        wake.setAttribute("visibility", "hidden");
    }

    function trace() {
        stopTrain();
        if (!motion.matches) return;
        const tail = 24;
        wake.replaceChildren();

        function segment(id, start, terminus) {
            const path = map.querySelector("#" + id);
            const line = document.createElementNS(map.namespaceURI, "use");
            line.setAttribute("href", "#" + id);
            wake.append(line);
            const car = document.createElementNS(map.namespaceURI, "g");
            car.innerHTML = '<rect x="-10" y="-4.5" width="20" height="9" rx="4"/><path d="M2 -2 v4 M6 -1.5 v3"/>';
            car.setAttribute("visibility", "hidden");
            trains.append(car);
            return { path, line, car, start, end: start + path.getTotalLength(), terminus };
        }

        let junction = 0;
        const segments = tracks.map((id, index) => {
            const leg = segment(id, junction, !branches.length && index === tracks.length - 1);
            junction = leg.end;
            return leg;
        });
        // All branches leave the last station on the shared track at the same time.
        for (const id of branches) segments.push(segment(id, junction, true));
        const total = Math.max(...segments.map((leg) => leg.end));
        wake.setAttribute("stroke-dasharray", `${tail} ${total + tail}`);
        trains.setAttribute("visibility", "visible");
        const startTime = performance.now();

        function travel(now) {
            const elapsed = now - startTime;
            if (elapsed >= 4500) {
                stopTrain();
                return;
            }
            // Hold the cars at their destinations for the last 250 milliseconds.
            const distance = Math.min(elapsed / 4250, 1) * total;
            for (const { path, line, car, start, end, terminus } of segments) {
                line.setAttribute("stroke-dashoffset", tail - distance + start);
                if (distance < start || (distance >= end && !terminus)) {
                    car.setAttribute("visibility", "hidden");
                    continue;
                }
                const along = Math.min(distance, end) - start;
                const point = path.getPointAtLength(along);
                const behind = path.getPointAtLength(Math.max(0, along - 0.5));
                const ahead = path.getPointAtLength(along + 0.5);
                const angle = Math.atan2(ahead.y - behind.y, ahead.x - behind.x) * 180 / Math.PI;
                car.setAttribute("transform", `translate(${point.x} ${point.y}) rotate(${angle})`);
                car.setAttribute("visibility", "visible");
            }
            wake.setAttribute("visibility", "visible");
            frame = requestAnimationFrame(travel);
        }

        frame = requestAnimationFrame(travel);
    }

    function selectStation(station) {
        const id = station.getAttribute("href").slice(1);
        for (const stop of stops) stop.toggleAttribute("data-selected", stop.id === id);
        for (const link of stations) link.removeAttribute("aria-current");
        station.setAttribute("aria-current", "step");
    }

    function announceStation() {
        const note = guide.querySelector("[data-selected]");
        stationStatus.textContent = note.querySelector("dt").textContent + ". " + note.querySelector("dd").textContent;
    }

    function setRoute(route) {
        selected = route;
        if (routes) route.checked = true;
        figure.dataset.route = route.value || "main";
        tracks = route.dataset.tracks.split(" ");
        branches = route.dataset.branches?.split(" ") ?? [];
        const active = new Set([...tracks, ...branches]);
        for (const rail of rails) {
            rail.toggleAttribute("data-inactive", !active.has(rail.getAttribute("href").slice(1)));
        }
    }

    function showRouteStart() {
        selectStation(map.querySelector(`.metro-station[href="#${selected.dataset.station}"]`));
    }

    if (routes) {
        routes.hidden = false;
        routes.addEventListener("change", (event) => {
            setRoute(event.target);
            showRouteStart();
            if (toggle.getAttribute("aria-expanded") === "true") announceStation();
            trace();
        });
        routes.addEventListener("keydown", (event) => {
            // Let the radio group handle arrows before mdBook changes the chapter.
            if (event.key === "ArrowLeft" || event.key === "ArrowRight") event.stopPropagation();
        });
    }

    function inspect(station) {
        stopTrain();
        const lines = station.dataset.routes?.split(" ");
        if (routes && lines && !lines.includes(selected.value)) {
            setRoute(routes.querySelector(`input[value="${lines[0]}"]`));
        }
        selectStation(station);
        toggle.setAttribute("aria-expanded", "true");
    }

    for (const station of stations) {
        station.addEventListener("click", (event) => {
            if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
            event.preventDefault();
            inspect(station);
            announceStation();
        });
    }

    setRoute(routes?.querySelector("input:checked") ?? figure);
    const initial = Array.from(stations).find((station) => station.getAttribute("href") === location.hash);
    if (initial) inspect(initial);
    else showRouteStart();
    toggle.hidden = false;
    toggle.addEventListener("click", () => {
        const expanded = toggle.getAttribute("aria-expanded") === "true";
        toggle.setAttribute("aria-expanded", String(!expanded));
        if (expanded) stationStatus.textContent = "";
        else announceStation();
    });
    play.hidden = false;
    play.addEventListener("click", trace);
    motion.addEventListener("change", stopTrain);

    if (!initial && motion.matches && "IntersectionObserver" in window) {
        const observer = new IntersectionObserver(([entry]) => {
            if (!entry.isIntersecting) return;
            observer.disconnect();
            trace();
        }, { threshold: 0.6 });
        observer.observe(map);
    }
});
