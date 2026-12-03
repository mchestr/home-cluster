<section class="landing-hero" aria-labelledby="introduction">
  <div class="hero-copy">
    <h1 id="introduction">Home cluster operations</h1>
    <p>Architecture and runbooks for my home Kubernetes cluster, running on Talos Linux and managed with Flux.</p>
    <div class="hero-actions">
      <a class="primary-action" href="notes/workstation-setup.html">Get started <span aria-hidden="true">→</span></a>
      <a class="text-action" href="notes/networking.html">Explore the architecture <span aria-hidden="true">→</span></a>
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
      <dd>Run the cluster from my phone with Codex, repository skills, and the knowledge base.</dd>
    </div>
  </dl>
</section>

<section id="overview" class="landing-section" aria-labelledby="how-the-cluster-fits-together">

## How the cluster fits together

Changes start in Git. Flux watches the manifests and reconciles workloads across three Talos nodes. The networking, storage, and monitoring guides explain what happens once those workloads are running.

<figure class="diagram">
  <ol class="system-flow">
    <li><strong>Git</strong><span>Manifests in <code>kubernetes/</code></span></li>
    <li><strong>Flux</strong><span>Reconciles cluster state</span></li>
    <li><strong>Kubernetes</strong><span>Runs on Talos Linux</span></li>
  </ol>
  <figcaption>The desired state moves from the repository to the cluster. See <a href="notes/application-deployment.html">Application Deployment</a> for the full reconciliation path.</figcaption>
</figure>

<ul class="section-links">
  <li><a href="notes/networking.html">Networking</a></li>
  <li><a href="notes/storage-operations.html">Storage</a></li>
  <li><a href="notes/observability.html">Observability</a></li>
  <li><a id="hardware" href="notes/hardware.html">Hardware and services</a></li>
</ul>
</section>
