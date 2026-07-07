"""Zinc Systems multi-agent API entrypoint."""

from contextlib import asynccontextmanager
from datetime import datetime
from html import escape

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse

from app.agents.bank_reconciliation.agent import agent as bank_reconciliation_agent
from app.agents.registry import list_agent_descriptors
from app.agents.router import router as agents_router
from app.config import Environment, settings
from app.models.database import init_sqlite_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan: initialise the local SQLite schema on startup."""
    init_sqlite_db()
    yield


app = FastAPI(
    title="Zinc Systems Agent Platform",
    description="Four-agent operational platform for SME finance workflows",
    version="2.0.0",
    lifespan=lifespan,
)

app.include_router(agents_router)


def _render_root_html() -> str:
    descriptors = list_agent_descriptors()
    implemented_count = sum(
        1 for descriptor in descriptors if descriptor.implementation_state == "implemented"
    )
    live_count = sum(1 for descriptor in descriptors if descriptor.status == "COMPLETE")
    accent_map = {
        1: "#1ab6ff",
        2: "#24d6a2",
        3: "#ff9f43",
        4: "#0f8cff",
    }
    cards = []
    for index, descriptor in enumerate(descriptors):
        status = descriptor.status.replace("_", " ").title()
        implementation = descriptor.implementation_state.replace("_", " ").title()
        accent = accent_map.get(descriptor.agent_number, "#1ab6ff")
        outputs = "".join(
            f'<span class="tag">{escape(output_name)}</span>'
            for output_name in descriptor.outputs[:4]
        )
        cards.append(
            f"""
            <section class="card" style="--accent:{accent}; --delay:{0.08 * index:.2f}s;">
                <div class="card-head">
                    <div>
                        <div class="eyebrow">Agent {descriptor.agent_number:02d}</div>
                        <h2>{escape(descriptor.name)}</h2>
                    </div>
                    <div class="chips">
                        <span class="chip status">{escape(status)}</span>
                        <span class="chip">{escape(implementation)}</span>
                    </div>
                </div>
                <p class="summary">{escape(descriptor.summary)}</p>
                <div class="tag-row">{outputs}</div>
                <div class="card-foot">
                    <span class="path">/api/agents/{escape(descriptor.slug)}</span>
                    <span class="doc">{escape(descriptor.architecture_document)}</span>
                </div>
            </section>
            """
        )

    return f"""
    <!DOCTYPE html>
    <html lang="en">
    <head>
        <meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title>Zinc Systems Agent Platform</title>
        <style>
            :root {{
                --bg: #edf3f6;
                --panel: rgba(255, 255, 255, 0.78);
                --panel-strong: rgba(255, 255, 255, 0.92);
                --line: rgba(19, 52, 74, 0.14);
                --text: #0d1b2a;
                --muted: #4c6579;
                --cyan: #1ab6ff;
                --teal: #24d6a2;
                --amber: #ff9f43;
                --blue: #0f8cff;
                --shadow: 0 24px 80px rgba(13, 27, 42, 0.10);
            }}
            * {{
                box-sizing: border-box;
            }}
            body {{
                margin: 0;
                font-family: Bahnschrift, "Segoe UI Variable", "Trebuchet MS", sans-serif;
                color: var(--text);
                background:
                    radial-gradient(circle at top left, rgba(26, 182, 255, 0.15), transparent 28%),
                    radial-gradient(circle at top right, rgba(36, 214, 162, 0.14), transparent 26%),
                    linear-gradient(180deg, #f6fbfd 0%, var(--bg) 60%, #e8eff3 100%);
                min-height: 100vh;
                overflow-x: hidden;
            }}
            body::before {{
                content: "";
                position: fixed;
                inset: 0;
                background-image:
                    linear-gradient(rgba(15, 140, 204, 0.08) 1px, transparent 1px),
                    linear-gradient(90deg, rgba(15, 140, 204, 0.08) 1px, transparent 1px);
                background-size: 72px 72px;
                mask-image: linear-gradient(180deg, rgba(0, 0, 0, 0.55), transparent 92%);
                pointer-events: none;
            }}
            body::after {{
                content: "";
                position: fixed;
                width: 36rem;
                height: 36rem;
                right: -10rem;
                top: -12rem;
                background: radial-gradient(circle, rgba(26, 182, 255, 0.22), transparent 66%);
                filter: blur(10px);
                pointer-events: none;
            }}
            main {{
                position: relative;
                max-width: 1180px;
                margin: 0 auto;
                padding: 28px 24px 72px;
            }}
            .shell {{
                border: 1px solid var(--line);
                background: rgba(255, 255, 255, 0.56);
                backdrop-filter: blur(18px);
                box-shadow: var(--shadow);
                border-radius: 28px;
                overflow: hidden;
            }}
            .topbar {{
                display: flex;
                justify-content: space-between;
                align-items: center;
                gap: 16px;
                padding: 18px 24px;
                border-bottom: 1px solid var(--line);
                background: rgba(255, 255, 255, 0.58);
            }}
            .brand {{
                display: flex;
                align-items: center;
                gap: 14px;
            }}
            .mark {{
                width: 14px;
                height: 14px;
                border-radius: 50%;
                background:
                    radial-gradient(circle at 30% 30%, #ffffff, rgba(255,255,255,0.28) 28%, transparent 30%),
                    linear-gradient(135deg, var(--cyan), var(--teal));
                box-shadow:
                    0 0 0 8px rgba(26, 182, 255, 0.08),
                    0 0 32px rgba(26, 182, 255, 0.38);
            }}
            .brand strong {{
                display: block;
                font-size: 0.9rem;
                letter-spacing: 0.08em;
                text-transform: uppercase;
            }}
            .brand span {{
                display: block;
                color: var(--muted);
                font-size: 0.88rem;
            }}
            .topbar nav {{
                display: flex;
                gap: 10px;
                flex-wrap: wrap;
            }}
            .nav-link {{
                color: var(--text);
                text-decoration: none;
                border: 1px solid var(--line);
                background: rgba(255, 255, 255, 0.7);
                padding: 10px 14px;
                border-radius: 999px;
                font-size: 0.85rem;
                transition: transform 140ms ease, border-color 140ms ease, box-shadow 140ms ease;
            }}
            .nav-link:hover {{
                transform: translateY(-1px);
                border-color: rgba(26, 182, 255, 0.36);
                box-shadow: 0 12px 24px rgba(26, 182, 255, 0.12);
            }}
            .hero {{
                display: grid;
                grid-template-columns: minmax(0, 1.3fr) minmax(280px, 0.8fr);
                gap: 24px;
                padding: 32px 24px 14px;
            }}
            .hero-copy {{
                animation: rise 620ms ease both;
            }}
            .eyebrow {{
                margin-bottom: 10px;
                color: var(--muted);
                letter-spacing: 0.16em;
                text-transform: uppercase;
                font-size: 0.72rem;
            }}
            h1 {{
                margin: 0;
                max-width: 10ch;
                font-size: clamp(3rem, 8vw, 5.75rem);
                line-height: 0.96;
                letter-spacing: -0.045em;
            }}
            p.lead {{
                max-width: 60ch;
                margin: 18px 0 0;
                color: var(--muted);
                font-size: 1.08rem;
                line-height: 1.7;
            }}
            .actions {{
                display: flex;
                gap: 12px;
                flex-wrap: wrap;
                margin-top: 24px;
            }}
            .button {{
                display: inline-flex;
                align-items: center;
                justify-content: center;
                gap: 8px;
                min-width: 160px;
                padding: 14px 18px;
                border-radius: 16px;
                text-decoration: none;
                font-weight: 600;
                letter-spacing: 0.01em;
                transition: transform 140ms ease, box-shadow 140ms ease, border-color 140ms ease;
            }}
            .button.primary {{
                color: #ffffff;
                background: linear-gradient(135deg, #149df1, #16c9c9);
                box-shadow: 0 18px 34px rgba(20, 157, 241, 0.28);
            }}
            .button.secondary {{
                color: var(--text);
                border: 1px solid rgba(19, 52, 74, 0.12);
                background: rgba(255, 255, 255, 0.72);
            }}
            .button:hover {{
                transform: translateY(-1px);
                box-shadow: 0 18px 30px rgba(13, 27, 42, 0.12);
            }}
            .hero-panel {{
                border: 1px solid var(--line);
                background:
                    linear-gradient(180deg, rgba(255,255,255,0.82), rgba(248,252,254,0.9)),
                    linear-gradient(135deg, rgba(26, 182, 255, 0.08), rgba(36, 214, 162, 0.08));
                border-radius: 24px;
                padding: 22px;
                min-height: 100%;
                position: relative;
                overflow: hidden;
                animation: rise 620ms ease 0.08s both;
            }}
            .hero-panel::before {{
                content: "";
                position: absolute;
                inset: auto -15% -20% auto;
                width: 13rem;
                height: 13rem;
                border-radius: 50%;
                background: radial-gradient(circle, rgba(26, 182, 255, 0.20), transparent 68%);
            }}
            .panel-title {{
                margin: 0 0 16px;
                font-size: 0.8rem;
                letter-spacing: 0.14em;
                text-transform: uppercase;
                color: var(--muted);
            }}
            .telemetry {{
                display: grid;
                gap: 12px;
            }}
            .telemetry-item {{
                display: grid;
                grid-template-columns: auto 1fr;
                gap: 12px 14px;
                align-items: baseline;
                padding: 12px 0;
                border-bottom: 1px solid rgba(19, 52, 74, 0.08);
            }}
            .telemetry-item:last-child {{
                border-bottom: 0;
            }}
            .metric {{
                font-size: 2rem;
                line-height: 1;
                letter-spacing: -0.04em;
            }}
            .telemetry-copy strong {{
                display: block;
                font-size: 0.94rem;
            }}
            .telemetry-copy span {{
                display: block;
                color: var(--muted);
                font-size: 0.85rem;
                line-height: 1.5;
            }}
            .stats {{
                display: grid;
                grid-template-columns: repeat(4, minmax(0, 1fr));
                gap: 14px;
                padding: 6px 24px 20px;
            }}
            .stat {{
                border: 1px solid var(--line);
                background: var(--panel-strong);
                border-radius: 20px;
                padding: 18px;
                animation: rise 620ms ease 0.14s both;
            }}
            .stat-label {{
                display: block;
                color: var(--muted);
                font-size: 0.78rem;
                letter-spacing: 0.14em;
                text-transform: uppercase;
            }}
            .stat-value {{
                display: block;
                margin-top: 10px;
                font-size: 2rem;
                line-height: 1;
                letter-spacing: -0.05em;
            }}
            .stat-note {{
                display: block;
                margin-top: 8px;
                color: var(--muted);
                font-size: 0.9rem;
                line-height: 1.5;
            }}
            .grid {{
                display: grid;
                grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
                gap: 18px;
                padding: 0 24px 24px;
            }}
            .card {{
                position: relative;
                border: 1px solid rgba(19, 52, 74, 0.12);
                background:
                    linear-gradient(180deg, rgba(255,255,255,0.92), rgba(249,252,254,0.90));
                padding: 22px;
                border-radius: 24px;
                box-shadow: 0 24px 38px rgba(13, 27, 42, 0.08);
                overflow: hidden;
                animation: rise 620ms ease both;
                animation-delay: var(--delay);
                transition: transform 160ms ease, box-shadow 160ms ease, border-color 160ms ease;
            }}
            .card::before {{
                content: "";
                position: absolute;
                inset: 0 auto auto 0;
                width: 100%;
                height: 3px;
                background: linear-gradient(90deg, var(--accent), transparent 75%);
            }}
            .card:hover {{
                transform: translateY(-4px);
                border-color: color-mix(in srgb, var(--accent) 44%, white);
                box-shadow: 0 26px 44px rgba(13, 27, 42, 0.12);
            }}
            .card-head {{
                display: flex;
                justify-content: space-between;
                gap: 16px;
                align-items: flex-start;
            }}
            h2 {{
                margin: 0;
                font-size: 1.35rem;
                line-height: 1.15;
            }}
            .chips {{
                display: flex;
                flex-direction: column;
                gap: 8px;
                align-items: flex-end;
            }}
            .chip {{
                display: inline-flex;
                align-items: center;
                justify-content: center;
                padding: 7px 11px;
                border-radius: 999px;
                border: 1px solid rgba(19, 52, 74, 0.10);
                background: rgba(255, 255, 255, 0.82);
                font-size: 0.74rem;
                line-height: 1;
                white-space: nowrap;
            }}
            .chip.status {{
                color: var(--accent);
                border-color: color-mix(in srgb, var(--accent) 42%, white);
                background: color-mix(in srgb, var(--accent) 8%, white);
            }}
            .summary {{
                margin: 16px 0;
                color: var(--muted);
                font-size: 0.96rem;
                line-height: 1.65;
            }}
            .tag-row {{
                display: flex;
                flex-wrap: wrap;
                gap: 8px;
                margin-bottom: 18px;
            }}
            .tag {{
                display: inline-flex;
                align-items: center;
                padding: 8px 10px;
                border-radius: 12px;
                background: rgba(13, 27, 42, 0.04);
                color: var(--text);
                font-size: 0.78rem;
                line-height: 1.2;
            }}
            .card-foot {{
                display: flex;
                flex-direction: column;
                gap: 6px;
                padding-top: 16px;
                border-top: 1px solid rgba(19, 52, 74, 0.08);
            }}
            .path {{
                font-family: "Cascadia Code", Consolas, monospace;
                font-size: 0.78rem;
                color: var(--text);
            }}
            .doc {{
                color: var(--muted);
                font-size: 0.82rem;
            }}
            .bottom-band {{
                display: grid;
                grid-template-columns: minmax(0, 1.1fr) minmax(240px, 0.9fr);
                gap: 18px;
                padding: 0 24px 24px;
            }}
            .surface {{
                border: 1px solid var(--line);
                background: var(--panel);
                border-radius: 24px;
                padding: 22px;
            }}
            .surface h3 {{
                margin: 0 0 12px;
                font-size: 1.05rem;
            }}
            .surface p {{
                margin: 0;
                color: var(--muted);
                line-height: 1.65;
            }}
            .surface code {{
                font-family: "Cascadia Code", Consolas, monospace;
                background: rgba(13, 27, 42, 0.05);
                padding: 2px 6px;
                border-radius: 6px;
            }}
            .surface ul {{
                margin: 16px 0 0;
                padding: 0;
                list-style: none;
            }}
            .surface li {{
                display: flex;
                justify-content: space-between;
                gap: 16px;
                padding: 12px 0;
                border-bottom: 1px solid rgba(19, 52, 74, 0.08);
                font-size: 0.92rem;
            }}
            .surface li:last-child {{
                border-bottom: 0;
                padding-bottom: 0;
            }}
            .surface .label {{
                color: var(--muted);
            }}
            @keyframes rise {{
                from {{
                    opacity: 0;
                    transform: translateY(12px);
                }}
                to {{
                    opacity: 1;
                    transform: translateY(0);
                }}
            }}
            @media (max-width: 980px) {{
                .hero,
                .bottom-band {{
                    grid-template-columns: 1fr;
                }}
                .stats {{
                    grid-template-columns: repeat(2, minmax(0, 1fr));
                }}
            }}
            @media (max-width: 720px) {{
                main {{
                    padding: 16px 14px 40px;
                }}
                .topbar,
                .hero,
                .stats,
                .grid,
                .bottom-band {{
                    padding-left: 16px;
                    padding-right: 16px;
                }}
                .topbar {{
                    flex-direction: column;
                    align-items: flex-start;
                }}
                .stats {{
                    grid-template-columns: 1fr;
                }}
                .card-head {{
                    flex-direction: column;
                }}
                .chips {{
                    align-items: flex-start;
                    flex-direction: row;
                    flex-wrap: wrap;
                }}
            }}
        </style>
    </head>
    <body>
        <main>
            <section class="shell">
                <div class="topbar">
                    <div class="brand">
                        <span class="mark" aria-hidden="true"></span>
                        <div>
                            <strong>Zinc Systems</strong>
                            <span>Autonomous finance operations platform</span>
                        </div>
                    </div>
                    <nav>
                        <a class="nav-link" href="/api/agents">Agent Registry</a>
                        <a class="nav-link" href="/api/status">Platform Status</a>
                        <a class="nav-link" href="/docs">API Docs</a>
                    </nav>
                </div>

                <section class="hero">
                    <div class="hero-copy">
                        <div class="eyebrow">Operational Finance, Rendered As Agents</div>
                        <h1>Clean control surface for four specialized workflows.</h1>
                        <p class="lead">
                            Bank reconciliation, invoice capture, VAT preparation, and payroll now sit
                            behind one platform entrypoint with isolated agent packages, bounded runtime
                            permissions, and direct API access through the shared registry.
                        </p>
                        <div class="actions">
                            <a class="button primary" href="/api/agents">Open Agent Registry</a>
                            <a class="button secondary" href="/docs">Inspect API Surface</a>
                        </div>
                    </div>

                    <aside class="hero-panel">
                        <div class="panel-title">System Pulse</div>
                        <div class="telemetry">
                            <div class="telemetry-item">
                                <div class="metric">{len(descriptors):02d}</div>
                                <div class="telemetry-copy">
                                    <strong>Registered agents</strong>
                                    <span>Each workflow is exposed through <code>/api/agents/&lt;slug&gt;</code>.</span>
                                </div>
                            </div>
                            <div class="telemetry-item">
                                <div class="metric">{implemented_count:02d}</div>
                                <div class="telemetry-copy">
                                    <strong>Implemented now</strong>
                                    <span>Bank, invoice, VAT, and payroll are all active in the repo.</span>
                                </div>
                            </div>
                            <div class="telemetry-item">
                                <div class="metric">{escape(settings.environment.value.upper())}</div>
                                <div class="telemetry-copy">
                                    <strong>Runtime environment</strong>
                                    <span>Permission boundaries remain environment-aware for local-file execution.</span>
                                </div>
                            </div>
                        </div>
                    </aside>
                </section>

                <section class="stats">
                    <article class="stat">
                        <span class="stat-label">Platform</span>
                        <span class="stat-value">v2.0</span>
                        <span class="stat-note">Unified multi-agent entrypoint with backward-compatible bank endpoints.</span>
                    </article>
                    <article class="stat">
                        <span class="stat-label">Live Today</span>
                        <span class="stat-value">{live_count:02d}</span>
                        <span class="stat-note">Agents marked complete in the platform registry.</span>
                    </article>
                    <article class="stat">
                        <span class="stat-label">Package Root</span>
                        <span class="stat-value">/agents</span>
                        <span class="stat-note">Per-agent modules live under <code>app/agents/</code>.</span>
                    </article>
                    <article class="stat">
                        <span class="stat-label">Surface</span>
                        <span class="stat-value">JSON</span>
                        <span class="stat-note">Status, logs, runs, and reports stay machine-readable by default.</span>
                    </article>
                </section>

                <section class="grid">
                    {''.join(cards)}
                </section>

                <section class="bottom-band">
                    <article class="surface">
                        <h3>Why this UI changed</h3>
                        <p>
                            The original landing page was structurally correct but visually soft and editorial.
                            This version is deliberately cleaner and more futuristic: light-grid background, sharper
                            telemetry blocks, restrained glow, and direct visibility into the agent registry.
                        </p>
                    </article>
                    <article class="surface">
                        <h3>Primary endpoints</h3>
                        <ul>
                            <li><span class="label">Registry</span><code>/api/agents</code></li>
                            <li><span class="label">Platform status</span><code>/api/status</code></li>
                            <li><span class="label">Health</span><code>/health</code></li>
                            <li><span class="label">Legacy bank run</span><code>/reconcile</code></li>
                        </ul>
                    </article>
                </section>
            </section>
        </main>
    </body>
    </html>
    """


@app.get("/", response_class=HTMLResponse)
def root():
    return HTMLResponse(content=_render_root_html())


@app.get("/api/status")
def api_status():
    descriptors = list_agent_descriptors()
    return {
        "service": "Zinc Systems Agent Platform",
        "version": "2.0.0",
        "environment": settings.environment.value,
        "status": "operational",
        "agent_count": len(descriptors),
        "agents": [
            {
                "agent_id": descriptor.agent_id,
                "slug": descriptor.slug,
                "name": descriptor.name,
                "status": descriptor.status,
                "implementation_state": descriptor.implementation_state,
            }
            for descriptor in descriptors
        ],
    }


@app.get("/logs")
def get_logs():
    return JSONResponse(content=bank_reconciliation_agent.collect_logs())


@app.get("/health")
def health():
    return {"status": "healthy", "timestamp": datetime.utcnow().isoformat()}


@app.post("/reconcile")
async def reconcile(
    bank_statement: UploadFile = File(..., description="Bank statement file (CSV)"),
    ledger: UploadFile = File(..., description="Internal ledger file (CSV/XLSX)"),
):
    raise HTTPException(
        status_code=410,
        detail="Use POST /api/agents/bank-reconciliation/run instead.",
    )


@app.post("/reconcile/files")
async def reconcile_from_paths(
    bank_file_path: str,
    ledger_file_path: str,
    output_dir: str = "output",
):
    raise HTTPException(
        status_code=410,
        detail="Use POST /api/agents/bank-reconciliation/run/files instead.",
    )
