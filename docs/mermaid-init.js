mermaid.initialize({
    startOnLoad: false,
    theme: "base",
    fontFamily: '"Open Sans", system-ui, sans-serif',
    fontSize: 15,
    themeCSS: `
        .node rect, .node circle, .node ellipse, .node polygon, .node path {
            fill: var(--bg);
            stroke: var(--ink-muted);
        }
        .node.path-highlight rect {
            fill: var(--accent-wash);
            stroke: var(--accent);
        }
        .cluster rect {
            fill: var(--surface);
            stroke: var(--rule);
        }
        .flowchart-link { stroke: var(--ink-muted); }
        .marker { fill: var(--ink-muted); stroke: var(--ink-muted); }
        .edgeLabel rect { fill: var(--surface); opacity: 1; }
        span.edgeLabel, .edgeLabel .labelBkg { background-color: var(--surface); }
        .nodeLabel, .nodeLabel p, .edgeLabel, .edgeLabel p, .cluster-label span {
            color: var(--fg);
        }
    `,
});

window.addEventListener("load", () => {
    const disclosures = document.querySelectorAll(".diagram-details");

    if (location.pathname.endsWith("/print.html")) {
        disclosures.forEach((details) => { details.open = true; });
    }

    function renderVisibleDiagrams() {
        const nodes = document.querySelectorAll(".mermaid:not([data-processed], details:not([open]) *)");
        if (nodes.length) mermaid.init(undefined, nodes);
    }

    disclosures.forEach((details) => details.addEventListener("toggle", renderVisibleDiagrams));
    renderVisibleDiagrams();
});
