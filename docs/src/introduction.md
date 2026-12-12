<section class="landing-hero" aria-labelledby="introduction">
  <div class="hero-copy">
    <h1 id="introduction">My home Kubernetes cluster</h1>
    <p>Flux deploys my apps to Talos. A Thunderbolt ring carries Ceph storage traffic. Hermes investigates alerts and sends the results to Signal.</p>
    <div class="hero-actions">
      <a class="primary-action" href="#overview">Explore the architecture <span aria-hidden="true">→</span></a>
      <a class="text-action" href="#runbooks">Find a runbook <span aria-hidden="true">→</span></a>
    </div>
  </div>
  <figure class="rack-figure">
    <a href="notes/hardware.html#hardware"><img src="assets/rack.webp" width="1080" height="1434" fetchpriority="high" alt="Home lab rack with three Minisforum nodes, network switches, a KVM and battery backup"></a>
    <figcaption><a href="notes/hardware.html#hardware">The home lab rack <span aria-hidden="true">→</span></a></figcaption>
  </figure>
</section>

<dl class="cluster-facts" aria-label="Cluster at a glance">
  <div><dt>Control plane</dt><dd>3 nodes</dd></div>
  <div><dt>Memory per node</dt><dd>96 GB</dd></div>
  <div><dt>Ceph disk per node</dt><dd>2 TB</dd></div>
</dl>

<section id="overview" class="landing-section" aria-labelledby="how-the-cluster-fits-together">

## How the cluster fits together

{{#include ../theme/gitops-map.html}}

<ul class="section-links">
  <li><a href="notes/networking.html">Networking</a></li>
  <li><a href="notes/storage.html">Storage</a></li>
  <li><a href="notes/observability.html">Observability</a></li>
  <li><a id="hardware" href="notes/hardware.html">Hardware and services</a></li>
  <li><a href="notes/faq.html">FAQ</a></li>
</ul>
</section>

<section class="landing-section" aria-labelledby="runbooks">
  <h2 id="runbooks">Find a runbook</h2>
  <dl class="runbook-index">
    <div>
      <dt><a href="notes/bootstrap.html">Bootstrap the cluster <span aria-hidden="true">→</span></a></dt>
      <dd>Prepare the hardware, install the core services, and hand off to Flux.</dd>
    </div>
    <div>
      <dt><a href="notes/application-deployment.html">Deploy an application <span aria-hidden="true">→</span></a></dt>
      <dd>Wire up a Helm release, select a gateway, and reconcile it with Flux.</dd>
    </div>
    <div>
      <dt><a href="notes/troubleshooting.html">Diagnose an outage <span aria-hidden="true">→</span></a></dt>
      <dd>Trace symptoms across pods, nodes, DNS, and certificates.</dd>
    </div>
    <div>
      <dt><a href="notes/disaster-recovery.html">Restore data <span aria-hidden="true">→</span></a></dt>
      <dd>Recover an application volume, a PostgreSQL database, or the whole cluster.</dd>
    </div>
    <div>
      <dt><a href="notes/ai-operations.html">Work with AI <span aria-hidden="true">→</span></a></dt>
      <dd>Run the cluster from my phone with Claude Code, repository skills, and the knowledge base.</dd>
    </div>
  </dl>
</section>
