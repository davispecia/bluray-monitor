"""Gera data/painel.html: tudo o que foi coletado, com busca, filtros e ordenação no navegador.

É um arquivo estático (os dados vão embutidos), refeito a cada execução: abre direto no navegador,
sem servidor.
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Dict, List, Tuple

from .config import Settings
from .db import Database


def dados(db: Database, s: Settings) -> List[dict]:
    c = db.conn
    filmes = {r["id"]: r for r in c.execute("SELECT * FROM catalogo_canonico")}

    # edição (idiomas) por url e, na falta, a melhor conhecida do filme+formato
    por_url: Dict[str, dict] = {}
    por_filme: Dict[Tuple[int, str], dict] = {}
    for r in c.execute("SELECT * FROM edicoes WHERE detalhado_em IS NOT NULL ORDER BY COALESCE(tem_ptbr, -1)"):
        e = {"ptbr": None if r["tem_ptbr"] is None else bool(r["tem_ptbr"]), "dub": r["dublagens"] or r["idioma"],
             "leg": r["legendas"], "estudio": r["estudio"]}
        por_url[r["url"]] = e
        por_filme[(r["filme_id"], r["formato"])] = e  # ordenado: a última é a com PT-BR, se houver

    alertas: Dict[Tuple[int, str], str] = {}
    for r in c.execute("SELECT filme_id, formato, MAX(data_alerta) d FROM alertas_enviados GROUP BY 1, 2"):
        alertas[(r["filme_id"], r["formato"])] = r["d"]

    grupos: Dict[tuple, Dict[str, list]] = defaultdict(lambda: defaultdict(list))
    for r in c.execute(
        "SELECT *, preco + COALESCE(frete, 0) AS total FROM historico_precos ORDER BY data_coleta"
    ):
        grupos[(r["filme_id"], r["formato"], r["condicao"])][r["data_coleta"]].append(r)

    limite_janela = (datetime.now() - timedelta(days=s.janela_media_dias)).isoformat(timespec="seconds")
    linhas = []
    for (fid, fmt, cond), coletas in grupos.items():
        f = filmes.get(fid)
        if f is None:
            continue
        datas = sorted(coletas)
        ultima = datas[-1]
        atuais = sorted(coletas[ultima], key=lambda r: r["total"])
        melhor = atuais[0]
        serie = [(d[:10], min(r["total"] for r in coletas[d])) for d in datas]
        anteriores = [x[1] for x in serie[:-1]]
        janela = [v for d, v in zip(datas[:-1], anteriores) if d >= limite_janela]  # sem a coleta atual
        mediana = median(janela) if len(janela) >= 2 else None
        ed = por_url.get(melhor["url"]) or por_filme.get((fid, fmt)) or {}
        teto = s.teto_barato.get(fmt)
        linhas.append({
            "t": f["titulo_ptbr"] or f["titulo_original"] or melhor["titulo_anuncio"],
            "o": f["titulo_original"] if f["titulo_original"] != f["titulo_ptbr"] else None,
            "a": f["ano"],
            "f": fmt,
            "c": cond,
            "k4": bool(f["tem_4k_oficial"]),
            "id": bool(f["resolvido"]),
            "p": round(melhor["total"], 2),
            "fr": melhor["frete"],
            "l": melhor["loja"],
            "u": melhor["url"],
            "an": melhor["titulo_anuncio"],
            "n": len(atuais),
            "mn": round(min(anteriores), 2) if anteriores else None,
            "md": round(mediana, 2) if mediana else None,
            "nc": len(datas),
            "vis": ultima[:16].replace("T", " "),
            "s": serie[-60:],
            "pt": ed.get("ptbr"),
            "dub": ed.get("dub"),
            "leg": ed.get("leg"),
            "est": ed.get("estudio"),
            "fx": bool(teto and melhor["total"] <= teto),
            "al": alertas.get((fid, fmt)),
            "out": [{"l": r["loja"], "p": round(r["total"], 2), "u": r["url"], "an": r["titulo_anuncio"]}
                    for r in atuais[1:6]],
        })
    return linhas


def gerar(db: Database, s: Settings, destino: Path) -> Path:
    linhas = dados(db, s)
    payload = json.dumps({
        "gerado": datetime.now().strftime("%d/%m/%Y %H:%M"),
        "tetos": s.teto_barato,
        "queda": s.queda_percentual_alerta,
        "linhas": linhas,
    }, ensure_ascii=False).replace("</", "<\\/")
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(HTML.replace("/*DADOS*/null", payload), encoding="utf-8")
    return destino


HTML = r"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Blu-ray Monitor — painel</title>
<style>
  :root { --bg:#fafaf9; --fg:#1c1917; --mut:#78716c; --line:#e7e5e4; --card:#fff; --acc:#2563eb;
          --ok:#15803d; --okbg:#dcfce7; --warn:#b45309; --warnbg:#fef3c7; --k4:#7c3aed; --k4bg:#ede9fe; }
  @media (prefers-color-scheme: dark) {
    :root { --bg:#0c0a09; --fg:#f5f5f4; --mut:#a8a29e; --line:#292524; --card:#1c1917; --acc:#60a5fa;
            --ok:#4ade80; --okbg:#14532d; --warn:#fbbf24; --warnbg:#451a03; --k4:#c4b5fd; --k4bg:#2e1065; }
  }
  * { box-sizing: border-box; }
  body { margin:0; font:14px/1.45 system-ui, -apple-system, sans-serif; background:var(--bg); color:var(--fg); }
  header { position:sticky; top:0; z-index:2; background:var(--bg); border-bottom:1px solid var(--line);
           padding:12px 20px; }
  h1 { font-size:17px; margin:0 0 10px; font-weight:600; }
  h1 small { color:var(--mut); font-weight:400; font-size:13px; margin-left:8px; }
  .filtros { display:flex; flex-wrap:wrap; gap:8px; align-items:center; }
  input[type=search], select { font:inherit; padding:6px 9px; border:1px solid var(--line); border-radius:7px;
           background:var(--card); color:var(--fg); }
  input[type=search] { width:260px; }
  .chips { display:flex; gap:4px; }
  .chip { font:inherit; padding:5px 10px; border:1px solid var(--line); border-radius:999px; background:var(--card);
          color:var(--fg); cursor:pointer; }
  .chip[aria-pressed=true] { background:var(--fg); color:var(--bg); border-color:var(--fg); }
  label.ck { display:flex; gap:5px; align-items:center; color:var(--fg); cursor:pointer; }
  .cont { color:var(--mut); margin-left:auto; }
  main { padding:8px 20px 40px; }
  table { width:100%; border-collapse:collapse; }
  th { text-align:left; font-weight:500; color:var(--mut); font-size:12px; padding:8px 6px;
       border-bottom:1px solid var(--line); white-space:nowrap; cursor:pointer; user-select:none; }
  th.num, td.num { text-align:right; font-variant-numeric:tabular-nums; }
  th[data-dir]::after { content: attr(data-dir); margin-left:3px; }
  td { padding:8px 6px; border-bottom:1px solid var(--line); vertical-align:top; }
  tr.lin { cursor:pointer; }
  tr.lin:hover td { background:var(--card); }
  .tit { font-weight:500; }
  .sub { color:var(--mut); font-size:12px; }
  .tag { display:inline-block; font-size:11px; padding:1px 6px; border-radius:4px; margin-right:3px;
         white-space:nowrap; }
  .t4k { background:var(--k4bg); color:var(--k4); }
  .tbd { background:var(--line); color:var(--fg); }
  .tok { background:var(--okbg); color:var(--ok); }
  .twa { background:var(--warnbg); color:var(--warn); }
  .preco { font-weight:600; }
  .desc { color:var(--ok); font-weight:500; }
  .alta { color:var(--warn); }
  a { color:var(--acc); text-decoration:none; }
  a:hover { text-decoration:underline; }
  tr.det td { background:var(--card); }
  .det-grid { display:grid; grid-template-columns: 1fr 1fr; gap:16px; padding:4px 0 8px; }
  .det-grid h4 { margin:0 0 6px; font-size:12px; color:var(--mut); font-weight:500; }
  svg.sp { display:block; }
  .vazio { padding:40px; text-align:center; color:var(--mut); }
  .mais { display:block; margin:16px auto; }
</style>
</head>
<body>
<header>
  <h1>Blu-ray Monitor <small id="gerado"></small></h1>
  <div class="filtros">
    <input type="search" id="q" placeholder="Buscar filme (PT ou original)…" autofocus>
    <div class="chips" role="group" aria-label="Formato">
      <button class="chip" data-f="" aria-pressed="true">Todos</button>
      <button class="chip" data-f="4k" aria-pressed="false">4K UHD</button>
      <button class="chip" data-f="1080p" aria-pressed="false">Blu-ray</button>
    </div>
    <select id="cond"><option value="">Novo e usado</option><option value="novo">Novo</option><option value="usado">Usado</option></select>
    <select id="loja"><option value="">Todas as lojas</option></select>
    <label class="ck"><input type="checkbox" id="ptbr"> Só com PT-BR confirmado</label>
    <label class="ck"><input type="checkbox" id="opo"> Só oportunidades</label>
    <label class="ck">até R$ <input type="search" id="max" inputmode="decimal" style="width:70px"></label>
    <span class="cont" id="cont"></span>
  </div>
</header>
<main>
  <table>
    <thead><tr>
      <th data-k="t">Filme</th>
      <th data-k="f">Formato</th>
      <th data-k="p" class="num" data-dir="↑">Preço</th>
      <th data-k="dv" class="num" title="Diferença para a mediana dos últimos 30 dias">vs mediana</th>
      <th data-k="mn" class="num">Mínima anterior</th>
      <th data-k="l">Loja</th>
      <th data-k="pt">Áudio / legendas</th>
    </tr></thead>
    <tbody id="tb"></tbody>
  </table>
  <div class="vazio" id="vazio" hidden>Nada encontrado com esses filtros.</div>
  <button class="chip mais" id="mais" hidden>Mostrar mais</button>
</main>
<script>
const D = /*DADOS*/null;
const $ = s => document.querySelector(s);
const brl = v => v == null ? "—" : v.toLocaleString("pt-BR", {style:"currency", currency:"BRL"});
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const norm = s => String(s ?? "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
for (const r of D.linhas) {
  r.dv = r.md ? (r.p / r.md - 1) * 100 : null;
  r.novaMin = r.mn != null && r.p < r.mn;
  r.op = r.fx || r.novaMin || (r.dv != null && r.dv <= -D.queda) || !!r.al;
  r.busca = norm([r.t, r.o, r.an].join(" "));
}
$("#gerado").textContent = `atualizado em ${D.gerado} · ${D.linhas.length} preços`;
for (const l of [...new Set(D.linhas.map(r => r.l))].sort())
  $("#loja").insertAdjacentHTML("beforeend", `<option>${esc(l)}</option>`);

const st = { f:"", k:"p", dir:1, lim:200, aberto:null };
function filtrar() {
  const q = norm($("#q").value).split(/\s+/).filter(Boolean);
  const cond = $("#cond").value, loja = $("#loja").value, so = $("#ptbr").checked, op = $("#opo").checked;
  const max = parseFloat($("#max").value.replace(",", "."));
  let out = D.linhas.filter(r => (!st.f || r.f === st.f) && (!cond || r.c === cond) && (!loja || r.l === loja)
    && (!so || r.pt === true) && (!op || r.op) && (isNaN(max) || r.p <= max) && q.every(w => r.busca.includes(w)));
  const k = st.k, d = st.dir;
  out.sort((a, b) => {
    const x = a[k], y = b[k];
    if (x == null && y == null) return a.p - b.p;
    if (x == null) return 1;
    if (y == null) return -1;
    return (typeof x === "string" ? x.localeCompare(y, "pt-BR") : x - y) * d || a.p - b.p;
  });
  return out;
}
function sparkline(s) {
  if (s.length < 2) return `<span class="sub">só uma coleta até agora (${s[0][0]})</span>`;
  const w = 260, h = 48, vs = s.map(x => x[1]), lo = Math.min(...vs), hi = Math.max(...vs), dx = w / (s.length - 1);
  const y = v => hi === lo ? h / 2 : 4 + (h - 8) * (1 - (v - lo) / (hi - lo));
  const pts = s.map((x, i) => `${(i * dx).toFixed(1)},${y(x[1]).toFixed(1)}`).join(" ");
  return `<svg class="sp" width="${w}" height="${h}"><polyline points="${pts}" fill="none" stroke="var(--acc)" stroke-width="2"/></svg>
    <span class="sub">${s.length} coletas · de ${s[0][0]} a ${s[s.length-1][0]} · faixa ${brl(lo)} – ${brl(hi)}</span>`;
}
function linha(r, i) {
  const fmt = r.f === "4k" ? `<span class="tag t4k">4K UHD</span>` : `<span class="tag tbd">Blu-ray</span>`;
  const tags = [
    r.c === "usado" ? `<span class="tag tbd">usado</span>` : "",
    r.f === "4k" && !r.k4 ? `<span class="tag twa" title="4K não confirmado no catálogo">4K?</span>` : "",
    r.novaMin ? `<span class="tag tok">nova mínima</span>` : "",
    r.fx ? `<span class="tag tok">faixa barata</span>` : "",
    r.al ? `<span class="tag tok" title="alertado no Telegram em ${r.al}">🔔</span>` : "",
  ].join("");
  const dv = r.dv == null ? `<span class="sub">—</span>`
    : `<span class="${r.dv <= -1 ? "desc" : r.dv >= 1 ? "alta" : ""}">${r.dv > 0 ? "+" : ""}${r.dv.toFixed(0)}%</span>`;
  const pt = r.pt === true ? `<span class="tag tok">PT-BR</span>` : r.pt === false ? `<span class="tag twa">sem PT-BR</span>` : `<span class="sub">não lido</span>`;
  const frete = r.fr === 0 ? "frete grátis"
    : r.fr && r.l === "Enjoei" ? `inclui ~${brl(r.fr)} de frete estimado`
    : r.fr ? `inclui ${brl(r.fr)} de frete` : "+ frete não informado";
  return `<tr class="lin" data-i="${i}">
    <td><div class="tit">${esc(r.t)}${r.a ? ` <span class="sub">(${r.a})</span>` : ""}</div>
        ${r.o ? `<div class="sub">${esc(r.o)}</div>` : ""}${tags}</td>
    <td>${fmt}</td>
    <td class="num"><span class="preco">${brl(r.p)}</span><div class="sub">${frete}</div></td>
    <td class="num">${dv}</td>
    <td class="num">${brl(r.mn)}</td>
    <td>${esc(r.l)}${r.n > 1 ? `<div class="sub">+${r.n - 1} anúncio(s)</div>` : ""}</td>
    <td>${pt}</td></tr>`;
}
function detalhe(r) {
  const outros = r.out.length ? r.out.map(o => `<div>${brl(o.p)} · ${esc(o.l)} · <a href="${esc(o.u)}" target="_blank" rel="noopener">${esc(o.an.slice(0, 70))}</a></div>`).join("")
    : `<span class="sub">nenhum outro anúncio nesta coleta</span>`;
  return `<tr class="det"><td colspan="7"><div class="det-grid">
    <div><h4>Melhor anúncio</h4><a href="${esc(r.u)}" target="_blank" rel="noopener">${esc(r.an)}</a>
      <div class="sub">visto em ${r.vis}${r.est ? ` · ${esc(r.est)}` : ""}</div>
      <h4 style="margin-top:12px">Histórico (menor preço por coleta)</h4>${sparkline(r.s)}
      <div class="sub">mediana 30 dias: ${brl(r.md)}</div></div>
    <div><h4>Áudio</h4><div>${esc(r.dub) || '<span class="sub">ainda não lido</span>'}</div>
      <h4 style="margin-top:10px">Legendas</h4><div>${esc(r.leg) || '<span class="sub">ainda não lido</span>'}</div>
      <h4 style="margin-top:10px">Outros anúncios</h4>${outros}</div>
  </div></td></tr>`;
}
let atual = [];
function render() {
  atual = filtrar();
  const vis = atual.slice(0, st.lim);
  $("#tb").innerHTML = vis.map((r, i) => linha(r, i) + (st.aberto === r ? detalhe(r) : "")).join("");
  $("#cont").textContent = `${atual.length} resultado(s)`;
  $("#vazio").hidden = atual.length > 0;
  $("#mais").hidden = atual.length <= st.lim;
}
$("#tb").addEventListener("click", e => {
  if (e.target.closest("a")) return;
  const tr = e.target.closest("tr.lin"); if (!tr) return;
  const r = atual[+tr.dataset.i]; st.aberto = st.aberto === r ? null : r; render();
});
document.querySelectorAll("th[data-k]").forEach(th => th.addEventListener("click", () => {
  const k = th.dataset.k; st.dir = st.k === k ? -st.dir : 1; st.k = k;
  document.querySelectorAll("th").forEach(t => t.removeAttribute("data-dir"));
  th.dataset.dir = st.dir > 0 ? "↑" : "↓"; render();
}));
document.querySelectorAll(".chip[data-f]").forEach(b => b.addEventListener("click", () => {
  st.f = b.dataset.f; document.querySelectorAll(".chip[data-f]").forEach(x => x.setAttribute("aria-pressed", x === b));
  st.lim = 200; render();
}));
for (const id of ["#q", "#cond", "#loja", "#ptbr", "#opo", "#max"]) $(id).addEventListener("input", () => { st.lim = 200; render(); });
$("#mais").addEventListener("click", () => { st.lim += 200; render(); });
render();
</script>
</body>
</html>
"""
