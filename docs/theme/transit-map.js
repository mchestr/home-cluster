document.querySelectorAll(".transit-map").forEach((figure) => {
    if (location.pathname.endsWith("/print.html")) return;

    const routes = figure.querySelector(".metro-routes");
    const stations = figure.querySelectorAll(".metro-station");
    const stops = figure.querySelectorAll(".metro-guide-stops > div");
    const play = figure.querySelector("[data-trace]");
    const train = figure.querySelector(".metro-train");
    const wake = figure.querySelector(".metro-wake");
    const [firstWake, secondWake] = wake.children;
    const rails = figure.querySelectorAll(".metro-rails use");
    const motion = matchMedia("(prefers-reduced-motion: no-preference)");
    let selected;
    let frame;

    function stopTrain() {
        cancelAnimationFrame(frame);
        train.setAttribute("visibility", "hidden");
        wake.setAttribute("visibility", "hidden");
    }

    function trace() {
        stopTrain();
        if (!motion.matches) return;
        const [first, second] = selected.dataset.tracks.split(" ").map(id => figure.querySelector("#" + id));
        const junction = first.getTotalLength();
        const total = junction + second.getTotalLength();
        firstWake.setAttribute("href", "#" + first.id);
        secondWake.setAttribute("href", "#" + second.id);
        const tailLength = 24;
        wake.setAttribute("stroke-dasharray", `${tailLength} ${total + tailLength}`);
        const duration = 4500;
        const start = performance.now();

        function travel(now) {
            const distance = Math.min((now - start) / duration, 1) * total;
            const beforeJunction = distance < junction;
            const track = beforeJunction ? first : second;
            const along = beforeJunction ? distance : distance - junction;
            // Keep the tail continuous as it crosses the junction between the tracks.
            firstWake.setAttribute("stroke-dashoffset", tailLength - distance);
            secondWake.setAttribute("stroke-dashoffset", tailLength - distance + junction);
            const point = track.getPointAtLength(along);
            const ahead = track.getPointAtLength(along + 0.5);
            const angle = Math.atan2(ahead.y - point.y, ahead.x - point.x) * 180 / Math.PI;
            train.setAttribute("transform", `translate(${point.x} ${point.y}) rotate(${angle})`);
            train.setAttribute("visibility", "visible");
            wake.setAttribute("visibility", "visible");
            if (distance < total) frame = requestAnimationFrame(travel);
            else stopTrain();
        }

        frame = requestAnimationFrame(travel);
    }

    function selectStation(station) {
        const id = station.getAttribute("href").slice(1);
        for (const stop of stops) stop.hidden = stop.id !== id;
        for (const link of stations) link.removeAttribute("aria-current");
        station.setAttribute("aria-current", "step");
    }

    function setRoute(input) {
        selected = input;
        input.checked = true;
        figure.dataset.route = input.value;
        const tracks = input.dataset.tracks.split(" ");
        for (const rail of rails) {
            rail.toggleAttribute("data-inactive", !tracks.includes(rail.getAttribute("href").slice(1)));
        }
    }

    function showRouteStart() {
        selectStation(figure.querySelector(`.metro-station[href="#${selected.dataset.station}"]`));
    }

    routes.addEventListener("change", (event) => {
        setRoute(event.target);
        showRouteStart();
        trace();
    });

    routes.addEventListener("keydown", (event) => {
        // Keep mdBook's chapter shortcuts out of the native radio group.
        if (event.key === "ArrowLeft" || event.key === "ArrowRight") event.stopPropagation();
    });

    function inspect(station) {
        stopTrain();
        const lines = station.dataset.routes?.split(" ");
        if (lines && !lines.includes(selected.value)) setRoute(routes.querySelector(`input[value="${lines[0]}"]`));
        selectStation(station);
    }

    for (const station of stations) {
        station.addEventListener("click", (event) => {
            if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
            event.preventDefault();
            inspect(station);
        });
    }

    setRoute(routes.querySelector("input:checked"));
    const initial = Array.from(stations).find((station) => station.getAttribute("href") === location.hash);
    if (initial) inspect(initial);
    else showRouteStart();
    figure.querySelector(".metro-guide-label").textContent = "Select a station";
    routes.hidden = false;
    play.hidden = false;
    play.addEventListener("click", trace);
    motion.addEventListener("change", stopTrain);

    if (!initial && motion.matches && "IntersectionObserver" in window) {
        const observer = new IntersectionObserver(([entry]) => {
            if (!entry.isIntersecting) return;
            observer.disconnect();
            trace();
        }, { threshold: 0.6 });
        observer.observe(figure.querySelector(".metro-map"));
    }
});
