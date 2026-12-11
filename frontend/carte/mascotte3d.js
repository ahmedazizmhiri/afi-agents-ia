/* Dalila en 3D (WebGL, Three.js) : personnage modélisé dans le code, à l'image de l'illustration (cheveux
 * châtains ondulés, lunettes, yeux marron, créoles dorées, veste bleue avec le badge de l'AFI, main qui présente).
 *
 * Le signal de parole vient de mascotte.js (api.etat) : la bouche est recalculée à chaque image (ouverture,
 * voyelles arrondies, sourire), les paupières clignent, la tête et les yeux suivent le pointeur, le buste respire et
 * la main accompagne la parole. Sans WebGL, ce module ne fait rien et la version 2D reste affichée.
 */
import * as THREE from "/static/vendor/three/three.module.js";

const M = window.DalilaMascotte;

const C = {
  peau: 0xfad2b4, nez: 0xf3b897, joues: 0xff8f8f, cheveux: 0x553019, cheveuxClair: 0x74431f,
  sourcils: 0x3e2416, levres: 0xd96f7b, bouche: 0x4a1418, dents: 0xfbfaf5, langue: 0xc85862,
  monture: 0x2a201c, veste: 0x2356b5, revers: 0x1c468f, chemise: 0xf6f6f3, or: 0xd8a23f,
};

function webgl() {
  try {
    const c = document.createElement("canvas");
    return !!(window.WebGLRenderingContext && (c.getContext("webgl2") || c.getContext("webgl")));
  } catch (_) { return false; }
}

const mat = (color, o = {}) => new THREE.MeshStandardMaterial({ color, roughness: 0.6, metalness: 0, ...o });

// ------------------------------------------------------------------------------------------------ géométries
function geoTete() {
  const g = new THREE.SphereGeometry(1, 72, 56);
  const p = g.attributes.position;
  for (let i = 0; i < p.count; i++) {
    let x = p.getX(i), y = p.getY(i), z = p.getZ(i);
    if (y < 0) { // bas du visage plus long et plus fin : menton doux
      const k = Math.pow(-y, 1.7);
      x *= 1 - 0.15 * k; z *= 1 - 0.1 * k; y *= 1.03;
    }
    p.setXYZ(i, x * 0.97, y, z * 0.92);
  }
  g.computeVertexNormals();
  return g;
}

/** Mèche effilée le long d'une courbe ; section aplatie, face large tournée vers l'extérieur. */
function meche(points, r0, r1, { plat = 0.5, centre = new THREE.Vector3(0, 0.1, -0.1), seg = 36, rad = 9, expo = 0.8, profil = null } = {}) {
  const courbe = new THREE.CatmullRomCurve3(points, false, "catmullrom", 0.5);
  const pos = [], idx = [];
  const P = new THREE.Vector3(), T = new THREE.Vector3(), R = new THREE.Vector3(), B = new THREE.Vector3();
  for (let i = 0; i <= seg; i++) {
    const u = i / seg;
    courbe.getPointAt(u, P);
    courbe.getTangentAt(u, T);
    R.copy(P).sub(centre);
    R.addScaledVector(T, -R.dot(T));
    if (R.lengthSq() < 1e-6) R.set(0, 0, 1);
    R.normalize();
    B.crossVectors(T, R).normalize();
    const r = r1 + (r0 - r1) * (profil ? profil(u) : Math.pow(1 - u, expo));
    for (let j = 0; j <= rad; j++) {
      const a = (j / rad) * Math.PI * 2;
      const cx = Math.cos(a) * r * plat, cy = Math.sin(a) * r;
      pos.push(P.x + R.x * cx + B.x * cy, P.y + R.y * cx + B.y * cy, P.z + R.z * cx + B.z * cy);
    }
  }
  for (let i = 0; i < seg; i++) {
    for (let j = 0; j < rad; j++) {
      const a = i * (rad + 1) + j, b = a + rad + 1;
      idx.push(a, b, a + 1, b, b + 1, a + 1);
    }
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  g.setIndex(idx);
  g.computeVertexNormals();
  return g;
}

function cadreArrondi(w, h, r) {
  const s = new THREE.Shape();
  s.moveTo(-w / 2 + r, -h / 2);
  s.lineTo(w / 2 - r, -h / 2); s.quadraticCurveTo(w / 2, -h / 2, w / 2, -h / 2 + r);
  s.lineTo(w / 2, h / 2 - r); s.quadraticCurveTo(w / 2, h / 2, w / 2 - r, h / 2);
  s.lineTo(-w / 2 + r, h / 2); s.quadraticCurveTo(-w / 2, h / 2, -w / 2, h / 2 - r);
  s.lineTo(-w / 2, -h / 2 + r); s.quadraticCurveTo(-w / 2, -h / 2, -w / 2 + r, -h / 2);
  return s;
}

function textureIris() {
  const c = document.createElement("canvas");
  c.width = 8; c.height = 128;
  const x = c.getContext("2d");
  const g = x.createLinearGradient(0, 0, 0, 128); // haut = centre de l'œil (pupille), bas = bord de l'iris
  g.addColorStop(0, "#0f0806"); g.addColorStop(0.3, "#140b07"); g.addColorStop(0.36, "#5a3216");
  g.addColorStop(0.6, "#8f5a2b"); g.addColorStop(0.82, "#6a3d1b"); g.addColorStop(0.9, "#2b170b");
  g.addColorStop(1, "#24130a");
  x.fillStyle = g; x.fillRect(0, 0, 8, 128);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

function textureBadge() {
  const c = document.createElement("canvas");
  c.width = c.height = 256;
  const x = c.getContext("2d");
  const peindre = (logo) => {
    x.clearRect(0, 0, 256, 256);
    x.fillStyle = "#ffffff"; x.beginPath(); x.arc(128, 128, 126, 0, Math.PI * 2); x.fill();
    if (logo) {
      const k = 220 / Math.max(logo.width, logo.height);
      x.drawImage(logo, 128 - (logo.width * k) / 2, 128 - (logo.height * k) / 2, logo.width * k, logo.height * k);
    }
  };
  peindre(null);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  const im = new Image();
  im.onload = () => { peindre(im); t.needsUpdate = true; };
  im.src = "/static/img/afi-logo-256-carre.png";
  return t;
}

// ------------------------------------------------------------------------------------------------ personnage
function construire() {
  const racine = new THREE.Group();
  const sonde = (geo) => new THREE.Mesh(geo, new THREE.MeshBasicMaterial({ side: THREE.DoubleSide }));
  const ray = new THREE.Raycaster();
  const surface = (mesh, x, y) => {
    ray.set(new THREE.Vector3(x, y, 6), new THREE.Vector3(0, 0, -1));
    const h = ray.intersectObject(mesh, false)[0];
    return h ? { p: h.point.clone(), n: h.face.normal.clone().normalize() } : { p: new THREE.Vector3(x, y, 0.9), n: new THREE.Vector3(0, 0, 1) };
  };
  const orienter = (obj, p, n, decal = 0) => {
    obj.position.copy(p).addScaledVector(n, decal);
    obj.lookAt(obj.position.clone().add(n));
  };

  // ---- buste : veste ouverte en V sur un haut blanc
  const buste = new THREE.Group();
  racine.add(buste);
  const geoVeste = new THREE.SphereGeometry(1, 64, 40);
  geoVeste.scale(1.38, 0.78, 0.64);
  geoVeste.translate(0, -2.08, -0.02);
  const pente = 0.42, yBas = -2.45; // ouverture en V : |x| < pente·(y − yBas), devant
  const plansV = [
    new THREE.Plane(new THREE.Vector3(1, -pente, 0), pente * yBas),
    new THREE.Plane(new THREE.Vector3(-1, -pente, 0), pente * yBas),
    new THREE.Plane(new THREE.Vector3(0, 0, -1), 0),
  ];
  const veste = new THREE.Mesh(geoVeste, mat(C.veste, { roughness: 0.7, clippingPlanes: plansV, clipIntersection: true }));
  const doublure = new THREE.Mesh(geoVeste, mat(0x163a7a, { roughness: 0.9, side: THREE.BackSide, clippingPlanes: plansV, clipIntersection: true }));
  buste.add(veste, doublure);
  const haut = new THREE.Mesh(new THREE.SphereGeometry(1, 48, 32), mat(C.chemise, { roughness: 0.8 }));
  haut.scale.set(0.74, 0.74, 0.52); haut.position.set(0, -2.0, -0.02);
  buste.add(haut);
  // revers : deux bandes plus sombres le long du V
  for (const cote of [-1, 1]) {
    const pts = [];
    for (let i = 0; i <= 6; i++) {
      const y = -1.36 - i * 0.16;
      const x = cote * pente * (y - yBas) + cote * 0.05;
      const z = 0.64 * Math.sqrt(Math.max(0, 1 - ((y + 2.08) / 0.78) ** 2 - (x / 1.38) ** 2)) + 0.02;
      pts.push(new THREE.Vector3(x, y, z));
    }
    buste.add(new THREE.Mesh(meche(pts, 0.09, 0.04, { plat: 0.25, centre: new THREE.Vector3(0, -2.1, -0.6), expo: 1 }),
      mat(C.revers, { roughness: 0.7, side: THREE.DoubleSide })));
  }
  // badge de l'AFI sur la poitrine
  const sVeste = sonde(geoVeste);
  const b = surface(sVeste, -0.7, -1.88);
  const badge = new THREE.Mesh(new THREE.CircleGeometry(0.22, 48), new THREE.MeshStandardMaterial({ map: textureBadge(), roughness: 0.35 }));
  orienter(badge, b.p, b.n, 0.02);
  buste.add(badge);
  const anneau = new THREE.Mesh(new THREE.TorusGeometry(0.22, 0.014, 8, 48), mat(0xc9ced6, { metalness: 0.8, roughness: 0.3 }));
  orienter(anneau, b.p, b.n, 0.022);
  buste.add(anneau);

  // cou
  const cou = new THREE.Mesh(new THREE.CylinderGeometry(0.25, 0.3, 0.8, 32), mat(C.peau));
  cou.position.set(0, -1.22, -0.05);
  buste.add(cou);

  // ---- bras et main qui présente (côté droit de l'image)
  const bras = new THREE.Group();
  buste.add(bras);
  const poignet = new THREE.Vector3(1.48, -1.32, 0.72);
  bras.add(new THREE.Mesh(meche([new THREE.Vector3(1.05, -2.75, 0.3), new THREE.Vector3(1.28, -2.0, 0.55),
    poignet.clone().add(new THREE.Vector3(-0.06, -0.06, 0))], 0.19, 0.13, { plat: 1, expo: 1, centre: new THREE.Vector3(0, -2, -1) }),
  mat(C.veste, { roughness: 0.7, side: THREE.DoubleSide })));
  const manchette = new THREE.Mesh(new THREE.TorusGeometry(0.115, 0.03, 10, 28), mat(C.chemise, { roughness: 0.8 }));
  manchette.position.copy(poignet).add(new THREE.Vector3(-0.05, -0.05, 0));
  manchette.lookAt(poignet.clone().add(new THREE.Vector3(0.3, 0.9, 0.25)));
  bras.add(manchette);
  const main = new THREE.Group();
  main.position.copy(poignet);
  bras.add(main);
  const peauMain = mat(C.peau);
  const paume = new THREE.Mesh(new THREE.SphereGeometry(1, 32, 20), peauMain);
  paume.scale.set(0.17, 0.065, 0.15); paume.position.set(0.12, 0.03, 0.02); paume.rotation.z = 0.3;
  main.add(paume);
  [[-0.075, 0.13], [-0.025, 0.15], [0.025, 0.145], [0.072, 0.12]].forEach(([dz, long], i) => {
    const d = new THREE.Mesh(new THREE.CapsuleGeometry(0.03, long, 4, 10), peauMain);
    d.rotation.z = -Math.PI / 2 + 0.55 + i * 0.04;
    d.position.set(0.28 + long * 0.3, 0.1 + long * 0.25, dz + 0.02);
    main.add(d);
  });
  const pouce = new THREE.Mesh(new THREE.CapsuleGeometry(0.032, 0.09, 4, 10), peauMain);
  pouce.position.set(0.06, 0.08, 0.17); pouce.rotation.set(-1.0, 0, -0.5);
  main.add(pouce);

  // ---- tête (pivot au cou)
  const pivot = new THREE.Group();
  pivot.position.set(0, -0.85, 0);
  racine.add(pivot);
  const tete = new THREE.Group();
  tete.position.set(0, 0.85, 0);
  pivot.add(tete);
  const geoT = geoTete();
  const peau = new THREE.MeshPhysicalMaterial({ color: C.peau, roughness: 0.58, sheen: 0.35, sheenColor: new THREE.Color(0xffb7a0), sheenRoughness: 0.6 });
  tete.add(new THREE.Mesh(geoT, peau));
  const sT = sonde(geoT);
  sT.updateMatrixWorld();

  // nez, joues
  const sn = surface(sT, 0, -0.24);
  const nez = new THREE.Mesh(new THREE.SphereGeometry(0.07, 24, 16), mat(C.nez));
  nez.scale.set(1, 0.78, 0.9);
  orienter(nez, sn.p, sn.n, -0.01);
  tete.add(nez);
  for (const cote of [-1, 1]) {
    const sj = surface(sT, cote * 0.5, -0.3);
    const joue = new THREE.Mesh(new THREE.CircleGeometry(0.12, 32),
      new THREE.MeshBasicMaterial({ color: C.joues, transparent: true, opacity: 0.14, depthWrite: false }));
    orienter(joue, sj.p, sj.n, 0.006);
    tete.add(joue);
  }

  // yeux : globe aplati, iris qui suit le regard, paupières qui clignent
  const yeux = [];
  const texIris = textureIris();
  for (const cote of [-1, 1]) {
    const se = surface(sT, cote * 0.34, 0.02);
    const oeil = new THREE.Group();
    orienter(oeil, se.p, se.n, -0.07);
    oeil.scale.set(1, 1, 0.6);
    tete.add(oeil);
    oeil.add(new THREE.Mesh(new THREE.SphereGeometry(0.19, 32, 24), mat(0xffffff, { roughness: 0.25 })));
    const regard = new THREE.Group();
    oeil.add(regard);
    const geoIris = new THREE.SphereGeometry(0.1915, 40, 12, 0, Math.PI * 2, 0, 0.62);
    geoIris.rotateX(Math.PI / 2);
    regard.add(new THREE.Mesh(geoIris, new THREE.MeshStandardMaterial({ map: texIris, roughness: 0.2 })));
    for (const [x, y, r] of [[-0.05, 0.06, 0.028], [0.045, -0.04, 0.013]]) {
      const reflet = new THREE.Mesh(new THREE.SphereGeometry(r, 12, 8), new THREE.MeshBasicMaterial({ color: 0xffffff }));
      reflet.position.set(x, y, Math.sqrt(0.193 ** 2 - x * x - y * y) + 0.002);
      oeil.add(reflet);
    }
    const geoPaup = new THREE.SphereGeometry(0.2, 32, 12, 0, Math.PI * 2, 0, Math.PI / 2);
    const haut = new THREE.Group();
    haut.add(new THREE.Mesh(geoPaup, peau));
    const cils = new THREE.Mesh(new THREE.TorusGeometry(0.2, 0.016, 8, 32, Math.PI), mat(0x1c1210, { roughness: 0.5 }));
    cils.rotation.x = Math.PI / 2;
    haut.add(cils);
    const aile = new THREE.Mesh(new THREE.ConeGeometry(0.022, 0.09, 8), mat(0x1c1210));
    aile.position.set(cote * 0.2, 0.01, 0.02); aile.rotation.z = -cote * 1.1;
    haut.add(aile);
    oeil.add(haut);
    const bas = new THREE.Mesh(new THREE.SphereGeometry(0.198, 32, 12, 0, Math.PI * 2, Math.PI / 2, Math.PI / 2), peau);
    bas.rotation.x = 0.95;
    oeil.add(bas);
    yeux.push({ regard, haut });
  }

  // lunettes
  const monture = mat(C.monture, { roughness: 0.3, metalness: 0.15 });
  const verre = new THREE.MeshStandardMaterial({ color: 0xffffff, transparent: true, opacity: 0.1, roughness: 0.05, depthWrite: false });
  const cadre = cadreArrondi(0.47, 0.37, 0.13);
  cadre.holes.push(cadreArrondi(0.39, 0.29, 0.1));
  const geoCadre = new THREE.ExtrudeGeometry(cadre, { depth: 0.03, bevelEnabled: true, bevelThickness: 0.008, bevelSize: 0.008, bevelSegments: 2, curveSegments: 10 });
  const lunettes = new THREE.Group();
  tete.add(lunettes);
  const zAvant = surface(sT, 0.34, 0.02).p.z + 0.1;
  for (const cote of [-1, 1]) {
    const c = new THREE.Mesh(geoCadre, monture);
    c.position.set(cote * 0.34, 0.03, zAvant);
    c.rotation.y = cote * 0.2;
    lunettes.add(c);
    const v = new THREE.Mesh(new THREE.ShapeGeometry(cadreArrondi(0.39, 0.29, 0.1)), verre);
    v.position.set(cote * 0.34, 0.03, zAvant + 0.012);
    v.rotation.y = cote * 0.2;
    lunettes.add(v);
    const branche = new THREE.Mesh(new THREE.BoxGeometry(0.03, 0.03, 0.8), monture);
    branche.position.set(cote * 0.62, 0.08, zAvant - 0.42);
    branche.rotation.y = -cote * 0.28;
    lunettes.add(branche);
  }
  lunettes.add(new THREE.Mesh(meche([new THREE.Vector3(-0.11, 0.1, zAvant + 0.04), new THREE.Vector3(0, 0.13, zAvant + 0.07),
    new THREE.Vector3(0.11, 0.1, zAvant + 0.04)], 0.018, 0.018, { plat: 1, expo: 1, seg: 12 }), monture));

  // sourcils
  const sourcils = new THREE.Group();
  tete.add(sourcils);
  for (const cote of [-1, 1]) {
    const pts = [[0.15, 0.335], [0.32, 0.385], [0.49, 0.33]].map(([x, y]) => {
      const s = surface(sT, cote * x, y);
      return s.p.addScaledVector(s.n, 0.025);
    });
    // plus épais au milieu, effilé aux deux bouts : un sourcil doux, pas froncé
    const geo = meche(pts, 0.027, 0.007, { plat: 0.55, seg: 16, centre: new THREE.Vector3(0, 0, 0),
      profil: (u) => Math.pow(Math.sin(Math.PI * Math.min(1, u * 1.15 + 0.08)), 0.7) });
    sourcils.add(new THREE.Mesh(geo, mat(C.sourcils, { side: THREE.DoubleSide })));
  }

  // créoles
  for (const cote of [-1, 1]) {
    const o = new THREE.Mesh(new THREE.TorusGeometry(0.075, 0.016, 10, 32), mat(C.or, { metalness: 0.9, roughness: 0.25 }));
    o.position.set(cote * 0.83, -0.42, 0.18);
    o.rotation.y = cote * 1.0;
    tete.add(o);
  }

  // cheveux : calotte, masse arrière, frange balayée, longues mèches ondulées
  const cheveux = new THREE.Group();
  tete.add(cheveux);
  const mCheveux = new THREE.MeshPhysicalMaterial({ color: C.cheveux, roughness: 0.55, sheen: 0.35, sheenColor: new THREE.Color(0x8a5a3a), sheenRoughness: 0.5, side: THREE.DoubleSide });
  const mClair = mCheveux.clone(); mClair.color = new THREE.Color(C.cheveuxClair);
  const calotte = new THREE.Mesh(new THREE.SphereGeometry(1.06, 64, 32, 0, Math.PI * 2, 0, 1.42), mCheveux);
  calotte.rotation.x = -0.3;
  calotte.scale.set(0.99, 1.02, 0.98);
  calotte.position.z = -0.02;
  cheveux.add(calotte);
  const masse = new THREE.Mesh(new THREE.SphereGeometry(1, 48, 32), mCheveux);
  masse.scale.set(1.0, 1.25, 0.72); masse.position.set(0, -0.5, -0.55);
  cheveux.add(masse);
  const centre = new THREE.Vector3(0, 0, 0);
  const crane = (x, y, z, marge = 0.06) => {
    const d = new THREE.Vector3(x, y, z).normalize();
    ray.set(centre, d);
    const h = ray.intersectObject(sT, false)[0];
    return d.multiplyScalar((h ? h.distance : 1) + marge);
  };
  const V = (x, y, z) => new THREE.Vector3(x, y, z);
  const ajouter = (pts, r0, r1, clair = false, plat = 0.45) =>
    cheveux.add(new THREE.Mesh(meche(pts, r0, r1, { plat }), clair ? mClair : mCheveux));
  // frange : de la raie (à gauche de l'image) vers la droite, au-dessus des lunettes
  for (let j = 0; j < 5; j++) {
    ajouter([crane(-0.36 + 0.05 * j, 1, 0.25 - 0.05 * j, 0.03), crane(-0.1 + 0.12 * j, 0.74 - 0.03 * j, 0.7, 0.06),
      crane(0.24 + 0.11 * j, 0.58 - 0.05 * j, 0.78, 0.06), crane(0.62 + 0.06 * j, 0.36 - 0.06 * j, 0.66, 0.06),
      V(0.96 + 0.04 * j, -0.05 - 0.12 * j, 0.42 - 0.04 * j)], 0.14, 0.02, j % 2 === 1);
  }
  // côté gauche du visage
  for (let j = 0; j < 3; j++) {
    ajouter([crane(-0.42 - 0.05 * j, 0.95, 0.25 - 0.1 * j, 0.03), crane(-0.75 - 0.03 * j, 0.6, 0.6 - 0.1 * j, 0.07),
      V(-0.98 - 0.04 * j, 0.15, 0.48 - 0.1 * j), V(-1.02 - 0.05 * j, -0.45, 0.42 - 0.08 * j),
      V(-1.08 - 0.04 * j, -1.0, 0.38 - 0.06 * j), V(-1.15 - 0.05 * j, -1.55, 0.45 - 0.05 * j)], 0.12, 0.025, j === 1);
  }
  // longues mèches de chaque côté, ondulées, jusqu'aux épaules
  for (const cote of [-1, 1]) {
    for (let k = 0; k < 9; k++) {
      const az = (55 + k * 12) * Math.PI / 180, el = (52 - k * 2) * Math.PI / 180, el2 = 22 * Math.PI / 180;
      const z0 = Math.cos(az) * 0.9;
      const ond = (i) => (i % 2 ? 1 : -1) * 0.06;
      // racine haut sur le crâne, puis la mèche épouse la tête avant de tomber : pas d'effet « couettes »
      ajouter([crane(cote * Math.sin(az) * Math.cos(el), Math.sin(el), Math.cos(az) * Math.cos(el), 0.03),
        crane(cote * Math.sin(az) * Math.cos(el2), Math.sin(el2), Math.cos(az) * Math.cos(el2), 0.07),
        V(cote * (1.02 + 0.03 * k + ond(1)), -0.05, z0 * 0.8),
        V(cote * (1.06 + 0.04 * k + ond(2)), -0.6, z0 * 0.6 + 0.08),
        V(cote * (1.04 + 0.05 * k + ond(3)), -1.1, 0.12 + z0 * 0.4),
        V(cote * (1.12 + 0.05 * k + ond(4)), -1.6, 0.32 - k * 0.05),
        V(cote * (1.18 + 0.05 * k), -2.0, 0.26 - k * 0.06)], 0.16, 0.03, k % 3 === 1);
    }
  }
  // texture du dessus : mèches fines depuis la raie
  for (let j = 0; j < 6; j++) {
    ajouter([crane(-0.38, 1, 0.1 - 0.15 * j, 0.03), crane(0.2, 1, -0.05 - 0.15 * j, 0.06),
      crane(0.85, 0.5, -0.1 - 0.15 * j, 0.06), crane(1, -0.1, -0.2 - 0.12 * j, 0.06)], 0.07, 0.03, j % 2 === 0, 0.3);
  }

  // ---- bouche : géométries recalculées à chaque image
  const sb = surface(sT, 0, -0.5);
  const bouche = new THREE.Group();
  orienter(bouche, sb.p, sb.n, 0.012);
  tete.add(bouche);
  const N = 24, RAD = 10;
  const geoCav = new THREE.BufferGeometry();
  geoCav.setAttribute("position", new THREE.Float32BufferAttribute(new Float32Array((2 * N + 1) * 3), 3));
  const idxCav = [];
  for (let i = 1; i <= 2 * N; i++) idxCav.push(0, i, i === 2 * N ? 1 : i + 1);
  geoCav.setIndex(idxCav);
  const cavite = new THREE.Mesh(geoCav, new THREE.MeshBasicMaterial({ color: C.bouche, side: THREE.DoubleSide }));
  cavite.position.z = -0.014;
  bouche.add(cavite);
  const geoLevre = () => {
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.Float32BufferAttribute(new Float32Array((N + 1) * (RAD + 1) * 3), 3));
    const idx = [];
    for (let i = 0; i < N; i++) {
      for (let j = 0; j < RAD; j++) {
        const a = i * (RAD + 1) + j, b2 = a + RAD + 1;
        idx.push(a, b2, a + 1, b2, b2 + 1, a + 1);
      }
    }
    g.setIndex(idx);
    return g;
  };
  const mLevres = new THREE.MeshPhysicalMaterial({ color: C.levres, roughness: 0.35, clearcoat: 0.4, clearcoatRoughness: 0.4, side: THREE.DoubleSide });
  const levreH = new THREE.Mesh(geoLevre(), mLevres), levreB = new THREE.Mesh(geoLevre(), mLevres);
  bouche.add(levreH, levreB);
  const dents = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), new THREE.MeshStandardMaterial({ color: C.dents, roughness: 0.3, side: THREE.DoubleSide }));
  dents.position.z = -0.006;
  bouche.add(dents);
  const langue = new THREE.Mesh(new THREE.SphereGeometry(1, 20, 12), mat(C.langue, { roughness: 0.5 }));
  langue.position.z = -0.011;
  bouche.add(langue);

  const majBouche = (o, rond, sourire) => {
    const w = 0.165 * (1 - 0.3 * rond) * (1 + 0.05 * sourire);
    const base = (s) => 0.032 * sourire * s * s - 0.008 * sourire;
    const prof = (s) => -0.025 * s * s;
    const ouv = 0.004 + 0.15 * o * (1 + 0.2 * rond);
    const U = (s) => base(s) + 0.02 * o * (1 - s * s);
    const L = (s) => base(s) - ouv * Math.pow(Math.max(0, 1 - s * s), 0.75 - 0.25 * rond);
    const pc = geoCav.attributes.position;
    pc.setXYZ(0, 0, (U(0) + L(0)) / 2, 0);
    for (let i = 0; i <= N; i++) { const s = -1 + (2 * i) / N; pc.setXYZ(1 + i, w * s, U(s), prof(s)); }
    for (let i = 1; i < N; i++) { const s = 1 - (2 * i) / N; pc.setXYZ(1 + N + i, w * s, L(s), prof(s)); }
    pc.needsUpdate = true;
    geoCav.computeBoundingSphere();
    const tube = (g, bord, epais, signe) => {
      const p = g.attributes.position;
      for (let i = 0; i <= N; i++) {
        const s = -1 + (2 * i) / N;
        const r = epais(s);
        const cy = bord(s) + signe * r * 0.8, cz = prof(s) + r * 0.35;
        for (let j = 0; j <= RAD; j++) {
          const a = (j / RAD) * Math.PI * 2;
          p.setXYZ(i * (RAD + 1) + j, w * s * (1 + 0.04 * Math.cos(a) * 0), cy + Math.cos(a) * r, cz + Math.sin(a) * r * 0.75);
        }
      }
      p.needsUpdate = true;
      g.computeVertexNormals();
      g.computeBoundingSphere();
    };
    tube(levreH.geometry, U, (s) => 0.006 + 0.015 * Math.pow(Math.max(0, 1 - s * s), 0.6), 1);
    tube(levreB.geometry, L, (s) => 0.007 + 0.019 * Math.pow(Math.max(0, 1 - s * s), 0.6), -1);
    const hauteur = U(0) - L(0);
    const hd = Math.min(0.036, Math.max(0, hauteur - 0.012) * 0.45);
    dents.visible = hd > 0.004;
    dents.scale.set(w * 1.2, hd, 1);
    dents.position.y = U(0) - hd / 2 - 0.003;
    langue.visible = o > 0.12;
    langue.scale.set(w * 0.62, Math.max(0.001, 0.03 * o), 0.002);
    langue.position.y = L(0) + 0.022 * o;
  };
  majBouche(0, 0, 1);

  return { racine, buste, bras, main, pivot, tete, yeux, sourcils, majBouche };
}

// ------------------------------------------------------------------------------------------------ rendu
const VUES = {
  buste: { cible: new THREE.Vector3(0.24, -0.5, 0), hauteur: 3.75 },
  visage: { cible: new THREE.Vector3(0, -0.05, 0), hauteur: 2.05 },
};
const pointeur = { x: 0, y: 0, t: -10 };
window.addEventListener("pointermove", (e) => { pointeur.x = e.clientX; pointeur.y = e.clientY; pointeur.t = performance.now() / 1000; }, { passive: true });

function monter(canvas2d, vueInit) {
  const canvas = document.createElement("canvas");
  canvas.className = canvas2d.className + " dalila3d";
  canvas.setAttribute("aria-hidden", "true");
  const renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true, powerPreference: "low-power" });
  renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1));
  renderer.localClippingEnabled = true;
  renderer.toneMapping = THREE.NeutralToneMapping;
  renderer.toneMappingExposure = 1.0;
  canvas2d.after(canvas);
  canvas2d.style.display = "none";

  const scene = new THREE.Scene();
  scene.add(new THREE.HemisphereLight(0xffffff, 0xc2a596, 1.2));
  const cle = new THREE.DirectionalLight(0xffffff, 2.1); cle.position.set(-3, 4, 6); scene.add(cle);
  const appoint = new THREE.DirectionalLight(0xfff0e0, 0.7); appoint.position.set(4, 0.5, 5); scene.add(appoint);
  const contre = new THREE.DirectionalLight(0xcfe0ff, 1.3); contre.position.set(2.5, 3, -5); scene.add(contre);
  const camera = new THREE.PerspectiveCamera(20, 1, 0.1, 50);
  const d = construire();
  scene.add(d.racine);

  let vue = vueInit;
  const regard = { yaw: 0, pitch: 0, ox: 0, oy: 0, prochain: 0, sx: 0, sy: 0 };
  let w0 = 0, h0 = 0, derniere = 0;

  function cadrer(w, h) {
    const v = VUES[vue] || VUES.buste;
    camera.aspect = w / h;
    const dist = v.hauteur / 2 / Math.tan(THREE.MathUtils.degToRad(camera.fov / 2));
    camera.position.set(v.cible.x, v.cible.y + 0.15, v.cible.z + dist);
    camera.lookAt(v.cible);
    camera.updateProjectionMatrix();
  }

  return {
    vue(v) { vue = v; w0 = 0; },
    dessiner(t, e) {
      const w = canvas.clientWidth, h = canvas.clientHeight;
      if (!w || !h || document.hidden) return;
      // au repos, 30 images par seconde suffisent (le GPU sert aussi au modèle de langage local)
      if (!e.parole && t - derniere < 1 / 31) return;
      derniere = t;
      if (w !== w0 || h !== h0) { renderer.setSize(w, h, false); cadrer(w, h); w0 = w; h0 = h; }
      const mvt = e.reduit ? 0 : 1;
      const parole = e.parole * mvt;

      // regard : vers le pointeur s'il bouge, sinon vers l'interlocuteur avec de petites saccades
      const r = canvas.getBoundingClientRect();
      const actif = t - pointeur.t < 4 && !e.parole;
      let ty = 0, tp = 0;
      if (actif) {
        ty = THREE.MathUtils.clamp((pointeur.x - (r.left + r.width / 2)) / (window.innerWidth * 0.5), -1, 1);
        tp = THREE.MathUtils.clamp((pointeur.y - (r.top + r.height * 0.3)) / (window.innerHeight * 0.5), -1, 1);
      } else if (t > regard.prochain) {
        regard.sx = (Math.random() - 0.5) * 0.25; regard.sy = (Math.random() - 0.5) * 0.15;
        regard.prochain = t + 1.2 + Math.random() * 2.5;
      }
      if (!actif) { ty = regard.sx; tp = regard.sy; }
      const k = Math.min(1, 0.08 * 60 / 60);
      regard.yaw += (ty * 0.32 - regard.yaw) * k;
      regard.pitch += (tp * 0.14 - regard.pitch) * k;
      regard.ox += (ty * 0.32 - regard.ox) * 0.25;
      regard.oy += (tp * 0.22 - regard.oy) * 0.25;

      const souffle = Math.sin(t * 2 * Math.PI / 3.8) * mvt;
      d.buste.scale.y = 1 + 0.006 * souffle;
      d.buste.position.y = 0.006 * souffle;
      d.pivot.position.y = -0.85 + 0.012 * souffle;
      const hoche = parole * (0.035 * Math.sin(t * 2 * Math.PI / 1.1) + 0.05 * e.ouverture);
      d.pivot.rotation.set(regard.pitch * mvt + hoche,
        (regard.yaw + Math.sin(t * 2 * Math.PI / 7.3) * 0.04) * mvt,
        (Math.sin(t * 2 * Math.PI / 5.9) * 0.025 + parole * Math.sin(t * 2 * Math.PI / 2.3) * 0.03) * mvt);
      d.racine.rotation.y = Math.sin(t * 2 * Math.PI / 9.1) * 0.03 * mvt;

      for (const y of d.yeux) {
        y.regard.rotation.set(-regard.oy * mvt, regard.ox * mvt, 0);
      }
      const c = (t - e.clin) / 0.16;
      const f = c >= 0 && c <= 1 && mvt ? 1 - Math.abs(c * 2 - 1) : 0;
      for (const y of d.yeux) y.haut.rotation.x = -1.05 + f * 1.97;
      d.sourcils.position.y = 0.008 + parole * 0.02 * Math.max(0, Math.sin(t * 2 * Math.PI / 2.7)) + f * -0.01;

      d.majBouche(e.ouverture, e.rond, 1 - 0.55 * parole);
      d.main.rotation.set(0, 0, (Math.sin(t * 2 * Math.PI / 4.1) * 0.04 - parole * (0.1 + 0.12 * Math.sin(t * 2 * Math.PI / 1.6))) * mvt);
      d.bras.rotation.z = parole * 0.02 * Math.sin(t * 2 * Math.PI / 1.6) * mvt;
      renderer.render(scene, camera);
    },
  };
}

if (M && webgl()) {
  try { M.moteur({ monter }); } catch (e) { /* la 2D reste affichée */ }
}
