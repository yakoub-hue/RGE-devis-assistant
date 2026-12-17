// Copilote Ateliers Michel : front sans framework ni build (ES modules), déployable tel quel sur Vercel.
const API = window.API_URL ?? "";
const $ = (s, el = document) => el.querySelector(s);
const page = $("#page");
const eur = (x) => x == null ? "—" : x.toLocaleString("fr-FR", { style: "currency", currency: "EUR", maximumFractionDigits: 0 });
const eur2 = (x) => x == null ? "—" : x.toLocaleString("fr-FR", { style: "currency", currency: "EUR" });
const pct = (x) => x == null ? "—" : `${(x * 100).toLocaleString("fr-FR", { maximumFractionDigits: 0 })} %`;
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const PRIO = { 1: "Métier", 2: "Manquant", 3: "Doublon", 4: "Format" };
const STATUTS = { signe: "Signé", envoye: "Envoyé", relance: "Relancé", en_attente: "En attente", perdu: "Perdu", a_refaire: "À refaire", inconnu: "Inconnu" };
const graphiques = [];

async function api(chemin, options = {}) {
  const r = await fetch(API + chemin, { headers: { "Content-Type": "application/json" }, ...options });
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail ?? msg; } catch (e) { /* corps non JSON */ }
    throw new Error(msg);
  }
  return r.json();
}

function toast(t) {
  const el = $("#toast"); el.textContent = t; el.classList.add("vu");
  setTimeout(() => el.classList.remove("vu"), 2600);
}

// Markdown minimal (gras, italique, listes) sur du texte déjà échappé
function md(t) {
  const lignes = esc(t).split("\n");
  let html = "", liste = false;
  for (const l of lignes) {
    const f = l.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/(^|\s)_(.+?)_(?=\s|$)/g, "$1<em>$2</em>");
    if (/^\s*- /.test(l)) { if (!liste) { html += "<ul>"; liste = true; } html += `<li>${f.replace(/^\s*- /, "")}</li>`; }
    else { if (liste) { html += "</ul>"; liste = false; } if (f.trim()) html += `<p style="margin:.2rem 0">${f}</p>`; }
  }
  return html + (liste ? "</ul>" : "");
}

const dateFr = (iso) => iso ? new Date(iso + "T00:00:00").toLocaleDateString("fr-FR") : "—";
const sourcesHtml = (s) => s && s.length ? `<div class="source">Source : ${s.map(esc).join(" · ")}</div>` : "";

function css(v) { return getComputedStyle(document.documentElement).getPropertyValue(v).trim(); }

function barres(canvas, labels, valeurs, { horizontal = false, format = (v) => v } = {}) {
  if (!window.Chart) return;
  // axe des valeurs : formaté ; axe des catégories : libellés par défaut (ne pas passer de callback)
  const ticks = (axeValeurs) => axeValeurs ? { color: css("--texte-2"), callback: (v) => format(v) } : { color: css("--texte-2") };
  const g = new Chart(canvas, {
    type: "bar",
    data: { labels, datasets: [{ data: valeurs, backgroundColor: css("--series-1"), borderRadius: 4, borderSkipped: "start",
                                 maxBarThickness: 28 }] },
    options: {
      indexAxis: horizontal ? "y" : "x", maintainAspectRatio: false, animation: false,
      plugins: { legend: { display: false },
                 tooltip: { callbacks: { label: (c) => format(c.parsed[horizontal ? "x" : "y"]) } } },
      scales: {
        x: { grid: { display: horizontal, color: css("--grille") }, ticks: ticks(horizontal), border: { display: false } },
        y: { grid: { display: !horizontal, color: css("--grille") }, ticks: ticks(!horizontal), border: { display: false } },
      },
    },
  });
  graphiques.push(g);
}

function tableDonnees(entetes, lignes) {
  return `<details class="donnees"><summary>Voir les données</summary><table><tr>${entetes.map((e) => `<th>${e}</th>`).join("")}</tr>
    ${lignes.map((l) => `<tr>${l.map((c) => `<td>${esc(c)}</td>`).join("")}</tr>`).join("")}</table></details>`;
}

// ====================================================================== pages
const pages = {
  async tableau() {
    const d = await api("/api/dashboard");
    const metier = d.anomalies.filter((a) => a.type === "metier").reduce((s, a) => s + a.nb, 0);
    const statuts = Object.entries(d.devis.par_statut).sort((a, b) => b[1].nb - a[1].nb);
    const sources = {};
    d.anomalies.forEach((a) => { sources[a.source] = (sources[a.source] || 0) + a.nb; });
    const src = Object.entries(sources).sort((a, b) => b[1] - a[1]);
    page.innerHTML = `
      <h1>Tableau de bord</h1><p class="sous">Activité 2026, issue du suivi de Bruno, de la compta et des documents scannés.</p>
      <div class="grille g4">
        <div class="carte tuile"><div class="lib">CA signé (HT)</div><div class="val">${eur(d.ca.signe_ht)}</div><div class="det">${d.devis.par_statut.signe?.nb ?? 0} devis signés</div></div>
        <div class="carte tuile"><div class="lib">CA prévisionnel (HT)</div><div class="val">${eur(d.previsionnel.previsionnel_ht)}</div><div class="det">signé + en cours × ${pct(d.previsionnel.taux_signature)}</div></div>
        <div class="carte tuile"><div class="lib">Devis en cours</div><div class="val">${eur(d.devis.en_cours_ht)}</div><div class="det">envoyés, relancés, en attente</div></div>
        <div class="carte tuile"><div class="lib">Taux de signature</div><div class="val">${pct(d.devis.taux_signature)}</div><div class="det">signés / (signés + perdus)</div></div>
        <div class="carte tuile"><div class="lib">Remises fournisseurs perdues</div><div class="val">${eur(d.achats_hors_accord)}</div><div class="det">achats hors accord (6 factures)</div></div>
        <div class="carte tuile"><div class="lib">Poses en dépassement</div><div class="val">${d.poses.depassements_25pct} / ${d.poses.nb}</div><div class="det">+25 % d'heures · écart global ${d.poses.ecart_heures_pct ?? "—"} %</div></div>
        <div class="carte tuile"><div class="lib">Alertes à traiter</div><div class="val">${d.alertes_metier}</div><div class="det">${metier} anomalies métier · <a href="#/alertes">voir</a></div></div>
      </div>
      <div class="carte" style="margin-top:1rem"><h2>Chantiers de la semaine · du ${dateFr(d.chantiers_semaine.du)} au ${dateFr(d.chantiers_semaine.au)}</h2>
        ${d.chantiers_semaine.note ? `<p class="sous" style="margin:.2rem 0 .6rem">${esc(d.chantiers_semaine.note)}</p>` : ""}
        <table><tr><th>Date</th><th>Client</th><th>Ville</th><th>Ouvrage</th><th>Équipe</th><th class="num">Heures prévues</th></tr>
        ${d.chantiers_semaine.poses.map((p) => `<tr><td>${dateFr(p.date_pose)}</td><td>${esc(p.client)}</td><td>${esc(p.ville)}</td><td>${esc(p.ouvrage)}</td><td>${esc(p.equipe)}</td><td class="num">${p.heures_prevues ?? "—"}</td></tr>`).join("")}</table>
        <p class="source">Source : ${esc(d.chantiers_semaine.source)}</p></div>
      <div class="grille g2" style="margin-top:1rem">
        <div class="carte"><h2>Montant signé par mois (HT, date du devis)</h2><div class="graph"><canvas id="g-mois"></canvas></div>
          ${tableDonnees(["Mois", "Devis émis", "Signé HT"], d.devis.par_mois.map((m) => [m.mois, m.nb, eur(m.signe_ht)]))}</div>
        <div class="carte"><h2>Devis par statut</h2><div class="graph"><canvas id="g-statut"></canvas></div>
          ${tableDonnees(["Statut", "Nombre", "Montant HT"], statuts.map(([k, v]) => [STATUTS[k] ?? k, v.nb, eur(v.montant_ht)]))}</div>
        <div class="carte"><h2>Anomalies par source</h2><div class="graph"><canvas id="g-src"></canvas></div>
          ${tableDonnees(["Source", "Anomalies"], src)}</div>
        <div class="carte"><h2>Chiffre d'affaires : trois sources qui ne se recoupent pas</h2>
          <table><tr><td>Signé (suivi des devis, HT)</td><td class="num">${eur(d.ca.signe_ht)}</td></tr>
          <tr><td>Facturé (compta, journal ventes)</td><td class="num">${eur(d.ca.facture)}</td></tr>
          <tr><td>Virements clients encaissés</td><td class="num">${eur(d.ca.encaisse_virements)}</td></tr>
          <tr><td>Virements non identifiés</td><td class="num">${d.ca.virements_non_identifies}</td></tr></table>
          <p class="det" style="color:var(--texte-2);font-size:.8rem">${esc(d.ca.note)}</p></div>
      </div>`;
    barres($("#g-mois"), d.devis.par_mois.map((m) => m.mois.slice(5) + "/" + m.mois.slice(2, 4)), d.devis.par_mois.map((m) => m.signe_ht), { format: eur });
    barres($("#g-statut"), statuts.map(([k]) => STATUTS[k] ?? k), statuts.map(([, v]) => v.nb), { horizontal: true });
    barres($("#g-src"), src.map(([k]) => k), src.map(([, v]) => v), { horizontal: true });
  },

  async alertes() {
    const metier = await api("/api/alertes/metier");
    const icone = { accord_expire: "🤝", devis_sans_reponse: "⏳", pre_devis_a_valider: "📝", regle_modifiee: "⚖️" };
    page.innerHTML = `<h1>Alertes</h1><p class="sous">D'abord ce qui demande une action, ensuite les anomalies trouvées dans les données.</p>
      <h2>À faire (${metier.length})</h2>
      <div class="carte defile" style="max-height:38vh;margin-bottom:1.5rem"><table>
        ${metier.map((a) => `<tr class="${/^D2026-\d+$/.test(a.cle) ? "clic" : ""}" data-devis="${esc(a.cle)}"><td><span class="badge p${a.gravite}">${["", "Urgent", "À prévoir", "Info"][a.gravite]}</span></td>
          <td>${icone[a.type] ?? ""} <strong>${esc(a.titre)}</strong><br><small style="color:var(--texte-2)">${esc(a.detail)}</small></td>
          <td><small style="color:var(--texte-2)">${esc(a.source)}</small></td></tr>`).join("")}</table></div>
      <h2>Anomalies dans les données</h2>
      <div class="filtres">
        <select id="f-source"><option value="">Toutes les sources</option>${["suivi_devis", "planning", "compta", "tarifs_perso", "devis_pdf", "factures", "regles"].map((s) => `<option>${s}</option>`).join("")}</select>
        <select id="f-type"><option value="">Tous les types</option><option value="metier">Métier</option><option value="manquant">Manquant</option><option value="doublon">Doublon</option><option value="format">Format</option></select>
        <input id="f-q" type="search" placeholder="Rechercher (TVA, avoir, Pasquier…)">
        <span id="f-n" class="sous" style="margin:0"></span>
      </div><div class="carte defile" id="liste"></div>`;
    const charger = async () => {
      const p = new URLSearchParams({ limite: 1000 });
      if ($("#f-source").value) p.set("source", $("#f-source").value);
      if ($("#f-type").value) p.set("type", $("#f-type").value);
      if ($("#f-q").value) p.set("q", $("#f-q").value);
      const rows = await api(`/api/alertes?${p}`);
      $("#f-n").textContent = `${rows.length} alerte(s)`;
      $("#liste").innerHTML = rows.length ? `<table><tr><th>Priorité</th><th>Source</th><th>Objet</th><th>Message</th><th>Valeur brute</th></tr>
        ${rows.map((r) => `<tr class="${/^D2026-\d+$/.test(r.cle) ? "clic" : ""}" data-devis="${esc(r.cle)}"><td><span class="badge p${r.priorite}">${PRIO[r.priorite]}</span></td>
          <td>${esc(r.source)}${r.ligne_source ? ` · l.${r.ligne_source}` : ""}</td><td>${esc(r.cle)}</td><td>${esc(r.message)}</td><td>${esc(r.valeur_brute)}</td></tr>`).join("")}</table>`
        : `<div class="vide">Aucune alerte.</div>`;
    };
    let t; ["f-source", "f-type"].forEach((id) => $("#" + id).onchange = charger);
    $("#f-q").oninput = () => { clearTimeout(t); t = setTimeout(charger, 250); };
    page.onclick = (e) => { const tr = e.target.closest("tr.clic"); if (tr) ficheDevis(tr.dataset.devis); };
    await charger();
  },

  async brief() {
    const b = await api("/api/brief?reformuler=true");
    page.innerHTML = `<h1>Brief du matin</h1><p class="sous">Calculé à partir des données ; un LLM peut seulement le reformuler, jamais ajouter un fait.</p>
      <div class="carte" style="font-size:1.05rem;line-height:1.7">${md(b.reformule || b.texte)}${sourcesHtml(b.sources)}</div>
      <div class="grille g2" style="margin-top:1rem">
        <div class="carte"><h2>Relances prioritaires</h2><table>${b.relances.map((r) => `<tr class="clic" data-devis="${esc(r.cle)}"><td>${esc(r.titre)}</td><td class="num">${eur(r.montant_ht)}</td></tr>`).join("") || "<tr><td>Aucune</td></tr>"}</table></div>
        <div class="carte"><h2>Pré-devis à finir</h2><ul class="liste-alertes">${b.pre_devis.map((p) => `<li>${esc(p.titre)} · ${esc(p.detail)}</li>`).join("") || "<li>Aucun</li>"}</ul>
          <h2 style="margin-top:1rem">Accords fournisseurs</h2><ul class="liste-alertes">${b.accords.map((a) => `<li>${esc(a.titre)}</li>`).join("") || "<li>Rien à signaler</li>"}</ul></div>
      </div>`;
    page.onclick = (e) => { const tr = e.target.closest("tr.clic"); if (tr) ficheDevis(tr.dataset.devis); };
  },

  async referentiel() {
    const [produits, regles, fournisseurs, journal] = await Promise.all(["produits", "regles", "fournisseurs", "journal"].map((x) => api(`/api/referentiel/${x}`)));
    const champ = (objet, cle, nom, val, type = "number", step = "0.01") =>
      `<input data-objet="${objet}" data-cle="${esc(cle)}" data-champ="${nom}" type="${type}" step="${step}" value="${esc(val ?? "")}" style="width:${type === "text" ? "190px" : "95px"}">`;
    page.innerHTML = `<h1>Référentiel</h1><p class="sous">Modifiez un tarif, un seuil ou un accord : le moteur de règles et le graphe sont recalculés, et chaque changement est tracé.</p>
      <div class="carte defile" style="max-height:none"><h2>Produits (${produits.length})</h2><table><tr><th>Réf.</th><th>Désignation</th><th>Uw / Ud / ΔR</th><th>Prix vente HT</th><th>Pose (h)</th><th>RGE</th></tr>
        ${produits.map((p) => `<tr><td>${esc(p.ref)}</td><td>${esc(p.designation)}</td><td>${champ("produits", p.ref, "uw", p.uw)}</td><td>${champ("produits", p.ref, "prix_vente_base_ht", p.prix_vente_base_ht)}</td><td>${champ("produits", p.ref, "temps_pose_h", p.temps_pose_h, "number", "0.5")}</td>
          <td title="${esc(p.raison)}">${p.eligible_rge ? `<span class="badge ok">${esc(p.regle)}</span>` : `<span class="badge p4">non</span>`}</td></tr>`).join("")}</table></div>
      <div class="grille g2" style="margin-top:1rem">
        <div class="carte"><h2>Règles RGE / TVA</h2><table><tr><th>Code</th><th>Seuil</th><th>Majoration pose %</th></tr>
          ${regles.map((r) => `<tr><td title="${esc(r.condition)}">${esc(r.code)}</td><td>${champ("regles", r.code, "seuil", r.seuil, "text")}</td><td>${champ("regles", r.code, "majoration_pose_pct", r.majoration_pose_pct, "number", "1")}</td></tr>`).join("")}</table></div>
        <div class="carte"><h2>Accords fournisseurs</h2><table><tr><th>Fournisseur</th><th>Actif</th><th>Remise %</th><th>Fin</th></tr>
          ${fournisseurs.map((f) => `<tr><td>${esc(f.id)}</td><td><input type="checkbox" data-objet="fournisseurs" data-cle="${esc(f.id)}" data-champ="accord_actif" ${f.accord_actif ? "checked" : ""}></td>
            <td>${champ("fournisseurs", f.id, "remise_pct", f.remise_pct, "number", "0.5")}</td><td>${champ("fournisseurs", f.id, "date_fin_accord", f.date_fin_accord, "date")}</td></tr>`).join("")}</table></div>
      </div>
      <div class="carte" style="margin-top:1rem"><h2>Journal des modifications</h2><table>${journal.map((j) => `<tr><td>${esc(j.horodatage.replace("T", " "))}</td><td>${esc(j.objet)} ${esc(j.cle)}</td><td>${esc(j.champ)}</td><td>${esc(j.ancienne_valeur)} → <strong>${esc(j.nouvelle_valeur)}</strong></td></tr>`).join("") || "<tr><td>Aucune modification</td></tr>"}</table></div>`;
    page.querySelectorAll("[data-objet]").forEach((el) => el.onchange = async () => {
      const v = el.type === "checkbox" ? el.checked : el.type === "number" ? (el.value === "" ? null : Number(el.value)) : el.value;
      try {
        await api(`/api/referentiel/${el.dataset.objet}/${encodeURIComponent(el.dataset.cle)}`, { method: "PATCH", body: JSON.stringify({ [el.dataset.champ]: v }) });
        toast("Enregistré · règles et graphe recalculés"); pages.referentiel();
      } catch (e) { toast(e.message); pages.referentiel(); }
    });
  },

  async demo() {
    const etapes = [
      ["#/brief", "1. Le brief du matin", "Ce qu'il y a à faire aujourd'hui : relances, pré-devis, accords qui expirent."],
      ["#/pre-devis", "2. Un pré-devis en 1 minute", "Collez : « Mme Chauvin, maison de 1985, 3 fenêtres pvc 2v, dépose de l'ancien bois, 2e étage sans ascenseur ». Vérifiez la TVA, les majorations, puis validez."],
      ["#/questions", "3. Une question au référentiel", "« Quelle TVA pour la baie alu des Gaudin ? » : la réponse cite sa règle et sa source."],
      ["#/alertes", "4. Les alertes", "Accords qui expirent dans 17 jours, devis sans réponse, anomalies TVA."],
      ["#/referentiel", "5. Bruno change une règle", "Passez le seuil RGE-VOLET-04 à « Delta R >= 0.22 » : le volet solaire devient éligible, l'alerte « règle modifiée » apparaît. Remettez « > 0.22 »."],
      ["#/graphe/D2026-018", "6. Le graphe", "Le devis D2026-018, son chantier, ses ouvrages, ses produits, ses règles et son PDF incohérent."],
      ["#/tableau", "7. Le tableau de bord", "CA signé, prévisionnel, taux de signature, remises perdues, chantiers de la semaine."],
    ];
    page.innerHTML = `<h1>Parcours de démo</h1><p class="sous">Sept étapes pour découvrir le copilote en 10 minutes. Données fictives.</p>
      <div class="grille" style="gap:.75rem">${etapes.map(([h, t, d]) => `<a class="carte" href="${h}" style="text-decoration:none;color:inherit"><strong>${t}</strong><br><span class="sous">${esc(d)}</span></a>`).join("")}</div>
      <div class="carte" style="margin-top:1rem" id="eval"><h2>Preuve : 10 questions de Bruno</h2><p class="sous">Chargement…</p></div>
      <div class="carte" style="margin-top:1rem" id="ia"><h2>Le modèle d'IA</h2><p class="sous">Chargement…</p></div>`;
    api("/api/ia").then((ia) => {
      $("#ia").innerHTML = `<h2>Le modèle d'IA : ${esc(ia.modele)} ${ia.disponible ? `<span class="badge ok">branché</span>` : `<span class="badge p4">non branché : mode déterministe</span>`}</h2>
        <p class="sous" style="margin:.2rem 0 .8rem">${ia.appels} appel(s) · coût estimé ${ia.cout_total_usd.toLocaleString("fr-FR", { maximumFractionDigits: 4 })} $ · tarif ${ia.prix_par_million.entree} $ / ${ia.prix_par_million.sortie} $ par million de tokens</p>
        ${ia.par_tache.length ? `<table><tr><th>Tâche</th><th class="num">Appels</th><th class="num">Depuis le cache</th><th class="num">Tokens (entrée / sortie)</th><th class="num">Coût $</th><th class="num">Latence moy.</th></tr>
          ${ia.par_tache.map((t) => `<tr><td>${esc(t.tache)}</td><td class="num">${t.appels}</td><td class="num">${t.depuis_cache}</td><td class="num">${t.tokens_entree} / ${t.tokens_sortie}</td><td class="num">${Number(t.cout_usd).toFixed(4)}</td><td class="num">${t.duree_moy_ms ?? "—"} ms</td></tr>`).join("")}</table>` : ""}
        <ul class="liste-alertes">${ia.garde_fous.map((g) => `<li>${esc(g)}</li>`).join("")}</ul>`;
    }).catch(() => { $("#ia").innerHTML = `<p class="sous">Suivi de l'IA indisponible sur cette version de l'API.</p>`; });
    try {
      const ev = await api("/api/eval");
      $("#eval").innerHTML = `<h2>Preuve : ${ev.justes}/${ev.total} réponses justes, ${ev.sourcees}/${ev.total} sourcées</h2>
        <table><tr><th>#</th><th>Question</th><th>Juste</th><th>Source</th></tr>${ev.details.map((q) => `<tr><td>${q.id}</td><td>${esc(q.question)}</td><td>${q.juste ? "✅" : "❌"}</td><td>${q.source ? "✅" : "❌"}</td></tr>`).join("")}</table>`;
    } catch (e) { $("#eval").innerHTML = `<p>${esc(e.message)}</p>`; }
  },

  async devis() {
    page.innerHTML = `<h1>Devis</h1><p class="sous">Suivi 2026 nettoyé. Cliquer une ligne pour la fiche complète.</p>
      <div class="filtres"><select id="f-statut"><option value="">Tous les statuts</option>${Object.entries(STATUTS).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select>
      <input id="f-q" type="search" placeholder="Client, ville, n°…"></div><div class="carte defile" id="liste"></div>`;
    let tous = [];
    const afficher = () => {
      const q = $("#f-q").value.toLowerCase();
      const rows = tous.filter((d) => !q || [d.numero, d.client, d.ville].join(" ").toLowerCase().includes(q));
      $("#liste").innerHTML = `<table><tr><th>N°</th><th>Date</th><th>Client</th><th>Ville</th><th class="num">Montant HT</th><th>TVA</th><th>Statut</th><th class="num">Alertes</th></tr>
        ${rows.map((d) => `<tr class="clic" data-devis="${d.numero}"><td>${d.numero}</td><td>${d.date_devis ?? "—"}</td><td>${esc(d.client)}</td><td>${esc(d.ville)}</td>
          <td class="num">${eur(d.montant_ht)}</td><td>${d.tva_pct ?? "?"} %${d.mention_rge ? " RGE" : ""}</td><td><span class="statut">${STATUTS[d.statut] ?? d.statut}</span></td>
          <td class="num">${d.nb_anomalies ? `<span class="badge p2">${d.nb_anomalies}</span>` : ""}</td></tr>`).join("")}</table>`;
    };
    const charger = async () => { tous = await api(`/api/devis${$("#f-statut").value ? `?statut=${$("#f-statut").value}` : ""}`); afficher(); };
    $("#f-statut").onchange = charger; $("#f-q").oninput = afficher;
    $("#liste").onclick = (e) => { const tr = e.target.closest("tr.clic"); if (tr) ficheDevis(tr.dataset.devis); };
    await charger();
  },

  async "pre-devis"() {
    const liste = await api("/api/pre-devis");
    page.innerHTML = `<h1>Pré-devis</h1><p class="sous">Une note de chantier devient un brouillon chiffré. La TVA et les majorations sont calculées par le moteur de règles ; rien ne part sans votre validation.</p>
      <div class="carte"><h2>Nouvelle note</h2>
        <textarea id="note" placeholder="Ex. : Mme Chauvin, maison de 1985, 3 fenêtres pvc 2v, dépose de l'ancien bois, 2e étage sans ascenseur"></textarea>
        <div style="display:flex;gap:.5rem;margin-top:.6rem"><button class="principal" id="creer">Créer le pré-devis</button></div></div>
      <div class="grille g2" style="margin-top:1rem" id="cartes">
        ${liste.map((p) => `<div class="carte clic" data-id="${p.id}" style="cursor:pointer">
          <div style="display:flex;justify-content:space-between;gap:.5rem"><strong>${esc(p.client_nom ?? "Client inconnu")}</strong><span class="badge ${p.statut === "valide" ? "ok" : p.statut === "rejete" ? "p1" : "p3"}">${p.statut}</span></div>
          <div class="sous" style="margin:.3rem 0">${esc(p.source)} · ${p.methode === "llm" ? "lu par LLM" : "lu par règles"}</div>
          <div>${p.calcul.lignes.map((l) => `${l.quantite ?? "?"} × ${esc(l.libelle)}`).join(" · ")}</div>
          <div class="total">${eur(p.total_ht)} HT</div></div>`).join("") || `<div class="vide">Aucun pré-devis.</div>`}</div>`;
    $("#creer").onclick = async () => {
      const texte = $("#note").value.trim();
      if (texte.length < 5) return toast("Note trop courte");
      $("#creer").disabled = true;
      try { const p = await api("/api/pre-devis", { method: "POST", body: JSON.stringify({ texte }) }); await pages["pre-devis"](); fichePreDevis(p.id, p.duree_ms); }
      catch (e) { toast(e.message); } finally { const b = $("#creer"); if (b) b.disabled = false; }
    };
    $("#cartes").onclick = (e) => { const c = e.target.closest("[data-id]"); if (c) fichePreDevis(+c.dataset.id); };
  },

  async questions() {
    const exemples = await api("/api/question/exemples");
    page.innerHTML = `<h1>Questions</h1><p class="sous">Posez une question sur vos devis, clients, produits, fournisseurs ou règles TVA.</p>
      <div class="puces">${exemples.map((e) => `<button>${esc(e)}</button>`).join("")}</div>
      <div class="fil" id="fil"></div>
      <form class="saisie" id="form"><input id="q" placeholder="Votre question…" autocomplete="off"><button class="principal">Envoyer</button></form>`;
    const poser = async (q) => {
      if (!q.trim()) return;
      $("#fil").insertAdjacentHTML("beforeend", `<div class="msg moi">${esc(q)}</div>`);
      $("#q").value = "";
      try {
        const r = await api("/api/question", { method: "POST", body: JSON.stringify({ question: q }) });
        const meta = { requete_nommee: `requête directe sur le graphe et les règles · ${r.intention}`, graphrag: "GraphRAG (LLM + graphe Neo4j)",
          agent: `agent IA · outils : ${(r.outils || []).map((o) => o.outil).join(", ") || "aucun"}`, aide: "aide", erreur: "erreur" }[r.methode];
        $("#fil").insertAdjacentHTML("beforeend", `<div class="msg copilote">${md(r.reponse)}
          ${r.exemples ? `<ul>${r.exemples.map((e) => `<li>${esc(e)}</li>`).join("")}</ul>` : ""}
          ${r.cypher ? `<details class="donnees"><summary>Requête Cypher</summary><pre>${esc(r.cypher)}</pre></details>` : ""}
          ${r.avertissement ? `<div class="source" style="border-color:var(--serious)">⚠️ ${esc(r.avertissement)}</div>` : ""}
          ${sourcesHtml(r.sources)}<div class="meta">${meta}</div></div>`);
      } catch (e) { $("#fil").insertAdjacentHTML("beforeend", `<div class="msg copilote">Erreur : ${esc(e.message)}</div>`); }
      $("#fil").lastElementChild.scrollIntoView({ behavior: "smooth", block: "end" });
    };
    $(".puces").onclick = (e) => { if (e.target.tagName === "BUTTON") poser(e.target.textContent); };
    $("#form").onsubmit = (e) => { e.preventDefault(); poser($("#q").value); };
  },

  async graphe(id) {
    page.innerHTML = `<h1>Graphe de connaissances</h1><p class="sous">Client → chantier → devis → produit → fournisseur → règle. Double-cliquer un nœud pour l'explorer.</p>
      <form class="filtres" id="form"><input id="gid" placeholder="D2026-018, Mme Pasquier, Porte d'entrée alu, K-Line…" style="min-width:340px" value="${esc(id ?? "D2026-018")}">
      <select id="prof"><option value="1">1 saut</option><option value="2" selected>2 sauts</option></select><button class="principal">Explorer</button></form>
      <div class="legende" id="legende"></div><div id="reseau"></div>`;
    const go = () => dessinerGraphe($("#gid").value.trim(), $("#prof").value);
    $("#form").onsubmit = (e) => { e.preventDefault(); go(); };
    await go();
  },
};

// ====================================================================== fiches
async function ficheDevis(numero) {
  try {
    const f = await api(`/api/devis/${encodeURIComponent(numero)}`);
    $("#modal-corps").innerHTML = `<h1>${esc(numero)}</h1><div style="margin:.75rem 0 1rem">${md(f.resume)}</div>
      ${f.anomalies.length ? `<h2>Anomalies (${f.anomalies.length})</h2><table>${f.anomalies.map((a) => `<tr><td><span class="badge p${a.priorite}">${PRIO[a.priorite]}</span></td><td>${esc(a.source)}</td><td>${esc(a.message)}</td></tr>`).join("")}</table>` : ""}
      ${f.pdf.length ? `<h2 style="margin-top:1rem">PDF associé</h2><p>${f.pdf.map((p) => `${esc(p.fichier)} : ${esc(p.client_nom)}, ${eur2(p.total_ht)} HT, TVA ${p.tva_pct} %`).join("<br>")}</p>` : ""}
      ${sourcesHtml(f.sources)}
      <p><a href="#/graphe/${encodeURIComponent(numero)}" onclick="document.getElementById('modal').close()">Voir dans le graphe →</a></p>`;
    $("#modal").showModal();
  } catch (e) { toast(e.message); }
}

async function fichePreDevis(id, dureeMs) {
  const p = await api(`/api/pre-devis/${id}`);
  if (dureeMs != null) p.duree_ms = dureeMs;
  const f = p.faits.faits, brouillon = p.statut === "brouillon";
  const tri = (v) => v === true ? "oui" : v === false ? "non" : "";
  $("#modal-corps").innerHTML = `<h1>Pré-devis · ${esc(p.client_nom ?? "client inconnu")}</h1>
    <p class="sous">${esc(p.source)} · statut <strong>${p.statut}</strong> · ${{ agent: "préparé par l'agent (LLM + outils)", llm: "lu par LLM", regles: "lu par règles" }[p.methode] ?? p.methode}${p.duree_ms != null ? ` · généré en ${(p.duree_ms / 1000).toLocaleString("fr-FR")} s (contre ~75 min à la main)` : ""}</p>
    ${p.faits.trace_agent ? `<details><summary>Appels d'outils de l'agent (${p.faits.trace_agent.length})</summary><ol>${p.faits.trace_agent.map((t) => `<li><code>${esc(t.outil)}</code> ${esc(JSON.stringify(t.arguments)).slice(0, 160)}</li>`).join("")}</ol></details>` : ""}
    <details><summary>Note d'origine</summary><pre style="white-space:pre-wrap">${esc(p.texte_note)}</pre></details>
    <h2 style="margin-top:1rem">Faits du chantier ${brouillon ? "(modifiables : le chiffrage se recalcule)" : ""}</h2>
    <div class="faits">
      <label>Type de local <select data-f="type_local" ${brouillon ? "" : "disabled"}>${["", "habitation", "professionnel", "collectivite", "mixte"].map((v) => `<option value="${v}" ${f.type_local === (v || null) ? "selected" : ""}>${v || "inconnu"}</option>`).join("")}</select></label>
      <label>Logement > 2 ans <select data-f="logement_plus_2_ans" ${brouillon ? "" : "disabled"}>${["", "oui", "non"].map((v) => `<option value="${v}" ${tri(f.logement_plus_2_ans) === v ? "selected" : ""}>${v || "inconnu"}</option>`).join("")}</select></label>
      ${[["depose_totale", "Dépose totale (+25 %)"], ["etage_sans_ascenseur", "Étage sans ascenseur (+15 %)"], ["hyper_centre", "Hyper-centre / ABF (+10 %)"], ["attestation_tva", "Attestation TVA reçue"]]
        .map(([k, l]) => `<label><input type="checkbox" data-f="${k}" ${f[k] ? "checked" : ""} ${brouillon ? "" : "disabled"}> ${l}</label>`).join("")}
    </div>
    <table><tr><th>Produit</th><th class="num">Qté</th><th class="num">Fourniture</th><th class="num">Pose</th><th class="num">Total HT</th><th>TVA</th></tr>
      ${p.calcul.lignes.map((l) => `<tr><td>${esc(l.libelle)}<br><small style="color:var(--texte-2)">${esc(l.ref_produit ?? "hors référentiel")}</small></td>
        <td class="num">${l.quantite ?? "?"}</td><td class="num">${eur2(l.pu_fourniture_ht)}</td><td class="num">${eur2(l.pu_pose_ht)}</td><td class="num">${eur2(l.total_ht)}</td>
        <td title="${esc(l.raison_tva)}">${l.tva_pct == null ? `<span class="badge p2">à vérifier</span>` : `${l.tva_pct} %`}<br><small style="color:var(--texte-2)">${esc(l.regle_tva ?? "")}</small></td></tr>`).join("")}
    </table>
    <p class="total">${eur2(p.calcul.total_ht)} HT · ${p.calcul.lignes.some((l) => l.tva_pct == null)
      ? `<span style="color:var(--serious)">TVA à déterminer</span>`
      : `TVA ${eur2(p.calcul.total_tva)} · <span style="color:var(--accent)">${eur2(p.calcul.total_ttc)} TTC</span>`}</p>
    ${p.calcul.majorations.length ? `<p>Majorations main-d'œuvre : ${p.calcul.majorations.map((m) => `${esc(m.raison)} +${m.valeur} % (${m.regle})`).join(", ")}</p>` : ""}
    ${p.calcul.mentions_obligatoires.length ? `<h2>Mentions obligatoires</h2><ul class="liste-alertes">${p.calcul.mentions_obligatoires.map((m) => `<li>${esc(m)}</li>`).join("")}</ul>` : ""}
    <h2>À vérifier</h2><ul class="liste-alertes">${[...p.calcul.alertes, ...(p.questions ?? [])].map((a) => `<li>${esc(a)}</li>`).join("") || "<li>Rien</li>"}</ul>
    ${brouillon ? `<div style="display:flex;gap:.5rem;justify-content:flex-end;margin-top:1rem"><button class="danger" id="rejeter">Rejeter</button><button class="principal" id="valider">Valider</button></div>` : ""}`;
  if (!$("#modal").open) $("#modal").showModal();
  if (!brouillon) return;
  $("#modal-corps").querySelectorAll("[data-f]").forEach((el) => el.onchange = async () => {
    const k = el.dataset.f;
    const v = el.type === "checkbox" ? el.checked : el.value === "" ? null : k === "logement_plus_2_ans" ? el.value === "oui" : el.value;
    try { await api(`/api/pre-devis/${id}`, { method: "PATCH", body: JSON.stringify({ faits: { [k]: v } }) }); fichePreDevis(id); }
    catch (e) { toast(e.message); }
  });
  const statuer = async (action) => {
    try { await api(`/api/pre-devis/${id}/${action}`, { method: "POST" }); toast(action === "valider" ? "Pré-devis validé" : "Pré-devis rejeté"); $("#modal").close(); pages["pre-devis"](); }
    catch (e) { toast(e.message); }
  };
  $("#valider").onclick = () => statuer("valider");
  $("#rejeter").onclick = () => statuer("rejeter");
}

// ====================================================================== graphe
const COULEURS = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]; // ordre fixe
const ORDRE_LABELS = ["Devis", "Client", "Chantier", "ProduitBruno", "Produit", "Fournisseur", "Regle", "Facture"];
const couleur = (label) => { const i = ORDRE_LABELS.indexOf(label); return i >= 0 ? COULEURS[i] : "#9c9c9c"; };
// au-delà de 8 types, les nœuds secondaires sont gris et se distinguent par la forme (jamais par la couleur seule)
const FORMES = { Pose: ["square", "■"], DevisPDF: ["diamond", "◆"], PreDevis: ["triangle", "▲"], AliasFournisseur: ["triangleDown", "▼"],
  Ouvrage: ["hexagon", "⬢"], Accord: ["star", "★"], Categorie: ["triangleDown", "▽"], Commercial: ["square", "□"], Anomalie: ["star", "☆"] };

async function dessinerGraphe(id, prof) {
  if (!window.vis) return toast("Bibliothèque graphe non chargée");
  try {
    const g = await api(`/api/graphe/voisinage?id=${encodeURIComponent(id)}&profondeur=${prof}`);
    const labels = [...new Set(g.noeuds.map((n) => n.label))];
    $("#legende").innerHTML = labels.map((l) => FORMES[l] ? `<em style="font-style:normal;color:var(--texte-2)">${FORMES[l][1]} ${l}</em>`
      : `<span style="--c:${couleur(l)}">${l}</span>`).join("");
    const nodes = new vis.DataSet(g.noeuds.map((n) => ({
      id: n.id, label: n.nom.length > 28 ? n.nom.slice(0, 26) + "…" : n.nom, title: `${n.label}\n${Object.entries(n.props).map(([k, v]) => `${k} : ${v}`).join("\n")}`,
      color: { background: couleur(n.label), border: css("--surface-1") }, borderWidth: 2, shape: FORMES[n.label]?.[0] ?? "dot", size: n.depart ? 22 : 12,
      font: { color: css("--texte"), size: 12 } })));
    const edges = new vis.DataSet(g.liens.map((l, i) => ({ id: i, from: l.source, to: l.cible, label: l.type, arrows: "to",
      font: { size: 9, color: css("--texte-2"), strokeWidth: 0 }, color: { color: css("--bord") }, width: 1.5 })));
    const net = new vis.Network($("#reseau"), { nodes, edges }, { physics: { stabilization: { iterations: 150 }, barnesHut: { springLength: 130 } },
      interaction: { hover: true, tooltipDelay: 120 } });
    net.on("doubleClick", (e) => { if (e.nodes.length) { const n = g.noeuds.find((x) => x.id === e.nodes[0]); $("#gid").value = n.id.split(":").slice(1).join(":"); dessinerGraphe($("#gid").value, prof); } });
  } catch (e) { $("#reseau").innerHTML = `<div class="vide">${esc(e.message)}</div>`; }
}

// ====================================================================== routeur
async function router() {
  graphiques.splice(0).forEach((g) => g.destroy());
  const [nom, ...arg] = location.hash.replace(/^#\/?/, "").split("/");
  const cle = pages[nom] ? nom : "tableau";
  document.querySelectorAll(".nav nav a").forEach((a) => a.classList.toggle("actif", a.dataset.page === cle));
  page.innerHTML = `<div class="vide">Chargement…</div>`;
  try { await pages[cle](arg.length ? decodeURIComponent(arg.join("/")) : undefined); }
  catch (e) {
    page.innerHTML = `<div class="carte vide"><h2>API injoignable</h2><p>${esc(e.message)}</p>
      <p>API utilisée : <code>${esc(API || location.origin)}</code>. Lancer l'API (<code>docker compose up</code>) ou ajouter <code>?api=https://votre-api</code> à l'adresse.</p></div>`;
  }
  page.focus();
}

async function etat() {
  try {
    const s = await api("/api/sante");
    $("#etat").innerHTML = `<span class="badge ok">API connectée</span><br>${s.devis} devis · base ${s.base}<br>
      Graphe : ${s.neo4j ? "Neo4j" : "en mémoire"}<br>LLM : ${s.llm.disponible ? esc(s.llm.modele) : "mode déterministe"}`;
  } catch (e) { $("#etat").innerHTML = `<span class="badge p1">API injoignable</span>`; }
}

window.addEventListener("hashchange", router);
window.addEventListener("load", () => { etat(); router(); });
