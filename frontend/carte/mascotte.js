/* Dalila animée : lèvres synchronisées sur la voix, clignements, respiration et gestes de la main.
 *
 * Ce module calcule le signal de parole et dessine la version 2D. Quand WebGL est disponible, mascotte3d.js
 * prend le relais du dessin (api.moteur) et lit le même signal (api.etat) ; la 2D reste la solution de repli.
 *
 * Calques 2D (img/) tirés de l'illustration : le corps sans la bouche, la bouche (dont la mâchoire se referme par
 * compression verticale), les yeux fermés et la main (qui pivote au poignet). Trois sources pilotent la bouche :
 * - la voix hébergée : amplitude réelle du signal audio (Web Audio) ;
 * - la voix du navigateur : mots annoncés par la synthèse (événements « boundary »), découpés en syllabes ;
 * - sans voix : syllabes estimées depuis le texte, pour une courte prise de parole.
 */
(() => {
  "use strict";

  const G = { // coordonnées dans l'illustration d'origine (1086 × 1448)
    corps: [330, 0, 610, 470], bouche: [470, 208, 78, 45], levre: 223, yeux: [432, 144, 136, 46],
    main: [736, 305, 169, 125], poignet: [752, 412], centreBouche: 509,
  };
  const VUES = { buste: [372, 18, 538, 422], visage: [405, 55, 210, 210] };
  const reduit = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const imgs = {};
  const pret = Promise.all(["corps", "bouche", "yeux", "main"].map((n) => new Promise((ok, ko) => {
    const im = new Image();
    im.onload = () => { imgs[n] = im; ok(); };
    im.onerror = ko;
    im.src = `/static/carte/img/dalila-${n}.webp`;
  })));

  const scenes = [];
  const s = {
    ouverture: 1, cible: 1, rond: 0, parle: false, syllabes: [], t0: 0, fin: 0,
    analyseur: null, donnees: null, niveau: 0, clin: 0, prochainClin: 1.5, geste: 0,
    o3: 0, // ouverture pour la 3D : 0 au repos (bouche fermée, souriante)
  };
  let moteur3d = null;

  function monter(sc) {
    if (!moteur3d || sc.rendu) return;
    try { sc.rendu = moteur3d.monter(sc.canvas, sc.vue); } catch (e) { sc.rendu = null; }
  }

  // ---------------------------------------------------------------------------------------- syllabes
  const VOYELLES = /[aeiouyàâäéèêëîïôöûüùœæ]+/gi;
  function syllabes(texte, debit = 1) {
    const out = [];
    let t = 0;
    for (const tok of texte.split(/(\s+|[,;:]+|[.!?؟…]+)/)) {
      if (!tok) continue;
      if (/^[.!?؟…]+$/.test(tok)) { t += 0.34 / debit; continue; }
      if (/^[,;:]+$/.test(tok)) { t += 0.2 / debit; continue; }
      if (/^\s+$/.test(tok)) { t += 0.035 / debit; continue; }
      const arabe = /[؀-ۿ]/.test(tok);
      const groupes = arabe ? Array(Math.max(1, Math.round(tok.length / 2.2))).fill("a")
        : (tok.match(VOYELLES) || (/\d/.test(tok) ? ["a", "e"] : ["e"]));
      for (const g of groupes) {
        const v = g.toLowerCase();
        const dur = (0.15 + Math.min(0.05, (v.length - 1) * 0.03)) / debit;
        const rond = /^[ouôöûüù]/.test(v) ? 1 : 0;
        const pic = (/^[aàâä]/.test(v) ? 1 : rond ? 0.72 : /^[eéèêëœ]/.test(v) ? 0.62 : 0.55) * (0.85 + Math.random() * 0.25);
        out.push({ t: t, d: dur, pic: Math.min(1, pic), rond });
        t += dur;
      }
    }
    return { liste: out, duree: t };
  }

  function programmer(texte, debit, decalage = 0) {
    const { liste, duree } = syllabes(texte, debit);
    const t0 = performance.now() / 1000 + decalage;
    s.syllabes = liste.map((x) => ({ ...x, t: x.t + t0 }));
    return t0 + duree;
  }

  // ---------------------------------------------------------------------------------------- API
  const api = {
    /** Courte prise de parole sans voix (la réponse s'affiche). */
    dire(texte, { max = 3.2 } = {}) {
      const court = texte.replace(/\s+/g, " ").slice(0, 160);
      s.parle = true;
      s.analyseur = null;
      s.fin = Math.min(programmer(court, 1.15), performance.now() / 1000 + max);
    },
    /** Voix du navigateur : début de l'énoncé (syllabes estimées, recalées à chaque mot annoncé). */
    debut(texte, debit = 1) {
      s.parle = true;
      s.analyseur = null;
      s.texte = texte;
      s.debit = debit;
      s.fin = Infinity;
      programmer(texte, debit);
    },
    mot(index, longueur) {
      if (!s.texte) return;
      const reste = s.texte.slice(index);
      const m = longueur ? reste.slice(0, longueur) : (reste.match(/^\S+/) || [""])[0];
      if (m) programmer(m, s.debit || 1);
    },
    /** Voix hébergée : la bouche suit l'amplitude réelle du signal. */
    audio(element) {
      try {
        const Ctx = window.AudioContext || window.webkitAudioContext;
        if (!Ctx) throw new Error("audio");
        api.ctx = api.ctx || new Ctx();
        if (api.ctx.state === "suspended") api.ctx.resume();
        const src = api.ctx.createMediaElementSource(element);
        const an = api.ctx.createAnalyser();
        an.fftSize = 1024;
        src.connect(an);
        an.connect(api.ctx.destination);
        s.analyseur = an;
        s.donnees = new Float32Array(an.fftSize);
        s.parle = true;
        s.fin = Infinity;
        s.syllabes = [];
      } catch (_) {
        api.debut(element.dataset.texte || "", 1);
      }
    },
    fin() {
      s.parle = false;
      s.analyseur = null;
      s.syllabes = [];
      s.texte = "";
      s.fin = 0;
    },
    attacher(canvas, vue = "buste") {
      const sc = { canvas, vue };
      scenes.push(sc);
      monter(sc);
      dessinerTout(performance.now() / 1000);
    },
    vue(canvas, vue) {
      const sc = scenes.find((x) => x.canvas === canvas);
      if (sc) { sc.vue = vue; sc.rendu?.vue(vue); }
      dessinerTout(performance.now() / 1000);
    },
    /** Moteur de rendu 3D : { monter(canvas, vue) -> { dessiner(t, etat), vue(v) } }. */
    moteur(m) {
      moteur3d = m;
      for (const sc of scenes) monter(sc);
    },
    etat() {
      return { ouverture: s.o3, rond: s.rond, parole: s.niveau, clin: s.clin, reduit };
    },
    get parle() { return s.parle; },
  };

  // ---------------------------------------------------------------------------------------- animation
  function ouvertureCourante(t) {
    if (s.analyseur) {
      s.analyseur.getFloatTimeDomainData(s.donnees);
      let e = 0;
      for (const v of s.donnees) e += v * v;
      const rms = Math.sqrt(e / s.donnees.length);
      return { o: Math.max(0, Math.min(1, (rms - 0.012) * 7)), rond: 0 };
    }
    for (const x of s.syllabes) {
      if (t >= x.t && t < x.t + x.d) return { o: x.pic * Math.sin(Math.PI * (t - x.t) / x.d), rond: x.rond };
    }
    return { o: 0.05, rond: 0 };
  }

  let precedent = 0;
  function boucle(ms) {
    const t = ms / 1000;
    const dt = Math.min(0.1, t - (precedent || t));
    precedent = t;
    if (s.parle && t > s.fin) api.fin();
    let cible3 = 0;
    if (s.parle) {
      const { o, rond } = ouvertureCourante(t);
      s.cible = o;
      cible3 = o;
      s.rond += (rond - s.rond) * Math.min(1, dt * 14);
    } else {
      s.cible = 1; // au repos : le sourire de l'illustration
      s.rond += (0 - s.rond) * Math.min(1, dt * 8);
    }
    const vitesse = s.cible > s.ouverture ? 30 : 18; // ouverture rapide, fermeture un peu plus lente
    s.ouverture += (s.cible - s.ouverture) * Math.min(1, dt * vitesse);
    s.o3 += (cible3 - s.o3) * Math.min(1, dt * (cible3 > s.o3 ? 30 : 18));
    s.niveau += ((s.parle ? 1 : 0) - s.niveau) * Math.min(1, dt * 3);
    // clignements : toutes les 2 à 6 s, 150 ms
    if (t > s.prochainClin) { s.clin = t; s.prochainClin = t + 2 + Math.random() * 4; }
    dessinerTout(t);
    requestAnimationFrame(boucle);
  }

  function dessinerTout(t) {
    for (const sc of scenes) {
      if (sc.rendu) sc.rendu.dessiner(t, api.etat());
      else if (imgs.corps) dessiner(sc, t);
    }
  }

  function dessiner({ canvas, vue }, t) {
    const [vx, vy, vw, vh] = VUES[vue];
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h) return;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
    }
    const ctx = canvas.getContext("2d");
    const k = Math.min(canvas.width / vw, canvas.height / vh);
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.setTransform(k, 0, 0, k, (canvas.width - vw * k) / 2 - vx * k, canvas.height - vh * k - vy * k);
    ctx.imageSmoothingQuality = "high";

    const mvt = reduit ? 0 : 1;
    const parole = s.niveau * mvt;
    const souffle = Math.sin(t * 2 * Math.PI / 3.8) * mvt;
    const balance = (Math.sin(t * 2 * Math.PI / 7.3) * 0.35 + parole * Math.sin(t * 2 * Math.PI / 2.3) * 0.6) * Math.PI / 180;
    const hoche = -parole * (0.6 + Math.max(0, s.ouverture - 0.3) * 1.6);

    ctx.save();
    ctx.translate(635, 900); ctx.rotate(balance); ctx.translate(-635, -900);   // balancement du buste
    ctx.translate(0, 470); ctx.scale(1, 1 + 0.004 * souffle); ctx.translate(0, -470 + hoche); // respiration
    const [cx, cy] = G.corps;
    ctx.drawImage(imgs.corps, cx, cy);

    // main : geste au poignet, plus ample quand elle parle
    const [px, py] = G.poignet;
    const angle = (Math.sin(t * 2 * Math.PI / 4.1) * 1.2 * mvt
                   - parole * (2.5 + 3 * Math.sin(t * 2 * Math.PI / 1.6))) * Math.PI / 180;
    ctx.save();
    ctx.translate(px, py); ctx.rotate(angle); ctx.translate(-px, -py);
    ctx.drawImage(imgs.main, G.main[0], G.main[1]);
    ctx.restore();

    // bouche : lèvre supérieure fixe, mâchoire comprimée selon l'ouverture
    const [bx, by, bw, bh] = G.bouche;
    const haut = G.levre - by;
    const comp = 0.28 + 0.72 * s.ouverture;
    const larg = 1 - 0.13 * s.rond;
    const x0 = G.centreBouche - (G.centreBouche - bx) * larg;
    ctx.drawImage(imgs.bouche, 0, 0, bw, haut, x0, by, bw * larg, haut);
    ctx.drawImage(imgs.bouche, 0, haut, bw, bh - haut, x0, G.levre, bw * larg, (bh - haut) * comp);

    // clignement : la paupière descend puis remonte
    const c = (t - s.clin) / 0.15;
    if (c >= 0 && c <= 1 && mvt) {
      const f = 1 - Math.abs(c * 2 - 1);
      const [ex, ey, ew, eh] = G.yeux;
      ctx.save();
      ctx.beginPath(); ctx.rect(ex, ey, ew, eh * Math.min(1, f * 1.15)); ctx.clip();
      ctx.drawImage(imgs.yeux, ex, ey);
      ctx.restore();
    }
    ctx.restore();
  }

  requestAnimationFrame(boucle);
  pret.catch(() => {
    for (const sc of scenes) if (!sc.rendu) sc.canvas.hidden = true;
  });
  window.DalilaMascotte = api;
})();
