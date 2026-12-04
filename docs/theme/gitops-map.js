(() => {
    const figure = document.querySelector(".schematic--cluster");
    if (!figure || location.pathname.endsWith("/print.html")) return;

    const routes = figure.querySelector(".metro-routes");
    const stations = figure.querySelectorAll(".metro-station");
    const stops = figure.querySelectorAll(".metro-guide-stops > div");
    const play = figure.querySelector("[data-trace]");
    const train = figure.querySelector(".metro-train");
    const wake = figure.querySelector(".metro-wake");
    const [branchWake, sharedWake] = wake.children;
    const sharedTrack = figure.querySelector("#gitops-shared-track");
    const motion = matchMedia("(prefers-reduced-motion: no-preference)");
    let frame;

    function stopTrain() {
        cancelAnimationFrame(frame);
        train.setAttribute("visibility", "hidden");
        wake.setAttribute("visibility", "hidden");
    }

    function trace() {
        stopTrain();
        if (!motion.matches) return;
        const branch = figure.querySelector("#gitops-" + figure.dataset.route + "-track");
        const junction = branch.getTotalLength();
        const total = junction + sharedTrack.getTotalLength();
        branchWake.setAttribute("href", "#" + branch.id);
        const tailLength = 24;
        wake.setAttribute("stroke-dasharray", `${tailLength} ${total + tailLength}`);
        const duration = 4500;
        const start = performance.now();

        function travel(now) {
            const distance = Math.min((now - start) / duration, 1) * total;
            const onBranch = distance < junction;
            const track = onBranch ? branch : sharedTrack;
            const along = onBranch ? distance : distance - junction;
            // Clip one continuous tail across the branch and the shared track at main.
            branchWake.setAttribute("stroke-dashoffset", tailLength - distance);
            sharedWake.setAttribute("stroke-dashoffset", tailLength - distance + junction);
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

    function setRoute(value) {
        routes.querySelector(`input[value="${value}"]`).checked = true;
        figure.dataset.route = value;
    }

    routes.addEventListener("change", (event) => {
        const route = event.target.value;
        setRoute(route);
        selectStation(figure.querySelector(".metro-station.metro-" + route));
        trace();
    });

    routes.addEventListener("keydown", (event) => {
        // Keep mdBook's chapter shortcuts out of the native radio group.
        if (event.key === "ArrowLeft" || event.key === "ArrowRight") event.stopPropagation();
    });

    function inspect(station) {
        stopTrain();
        if (station.classList.contains("metro-app")) setRoute("app");
        if (station.classList.contains("metro-update")) setRoute("update");
        selectStation(station);
    }

    for (const station of stations) {
        station.addEventListener("click", (event) => {
            if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
            event.preventDefault();
            inspect(station);
        });
    }

    setRoute(routes.querySelector("input:checked").value);
    const initial = Array.from(stations).find((station) => station.getAttribute("href") === location.hash);
    if (initial) inspect(initial);
    else selectStation(figure.querySelector(".metro-station.metro-" + figure.dataset.route));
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
})();
