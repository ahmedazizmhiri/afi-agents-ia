"""Forme de la réponse et périmètre de Dalila : « en détail », « synthèse courte », « sous forme de tableau »,
corrections (« non, plutôt 2 000 m² ») et questions hors sujet (calcul, culture générale).

Tout est déterministe. Une demande de forme seule (« Explique-moi en détail ») rejoue la dernière question de fond
de la session avec le rendu demandé ; accompagnée d'une vraie question, elle ne change que le rendu.
"""
from __future__ import annotations

import re

from ..core.textnorm import normalize

DETAIL, SYNTHESE, TABLEAU = "detail", "synthese", "tableau"

# Sur le texte normalisé (minuscules, sans accents, ponctuation retirée, arabe unifié)
_TABLEAU = re.compile(r"\b(tableau|tableaux|table|tabular|jadwel|jadwal|tabelle|tablo|tabloda)\b|جدول")
_TABLEAU_EXCLU = re.compile(r"\btableau de bord\b")
_DETAIL = re.compile(r"\b(en details?|detaillee?s?|detailler|plus de details?|in detail|detailed|more details?|"
                     r"b ?tafsil|bel ?tafsil|bi ?tafsil|bil ?tafsil|ausfuhrlich|im detail|detayli|ayrintili|ayrıntılı)\b|بالتفصيل|تفصيل")
_SYNTHESE = re.compile(r"\b(synthese|resume|resumer|resumez|en bref|bref|courte?|summary|summari[sz]e|short|briefly|"
                       r"mo5tasar|mokhtasra?|mukhtasar|mkhtasra?|khtasar|zusammenfassung|kurz|ozet|kisaca)\b|ملخص|لخص|اختصر|باختصار")

# Mots sans contenu propre dans une demande de forme : s'il ne reste qu'eux, la demande porte sur la réponse
# précédente (« Résume-moi les étapes sous forme de tableau »).
_VIDES = frozenset("""
moi me m les la le l des de du d un une en sous forme plus svp stp sil te plait please explique expliquer expliquez
explain fais faire faites fait donne donner donnez montre montrer montrez peux pouvez peut tu vous je j veux voudrais
ca cela ceci etapes etape procedure procedures resultats resultat reponse reponses version et ou encore again the it
that this as a an in give show can could you steps step results answer more mais avec ainsi detail details
a3tini 3tini atini warini fasarli fassarli fasserli ya b el fi w ena n7eb nheb
gib mir bitte die der das als zeig schritte ergebnisse
bana ver goster adimlar sonuclar olarak
لي اعطيني عطيني اشرح اشرحلي فسر فسرلي وضح المراحل مراحل الخطوات خطوات النتائج في على شكل من فضلك ممكن
اكثر هذا هذه ذلك و
""".split())

# Correction d'un critère : marqueur en tête de message (« non, … ») ou expression de correction.
_CORRECTION_TETE = re.compile(r"^\s*(non|no|nope|nan|la+|la2|lé|nein|hayir|hayır|لا|لالا)\s*[,.!؛،:-]", re.I)
_CORRECTION = re.compile(r"\b(plutot|finalement|en fait|je voulais dire|je me suis trompe|au lieu de|correction|"
                         r"je corrige|rather|actually|instead|i meant|bel 3aks|9assdi|9sedt|lieber|eher|"
                         r"aslinda|yerine)\b|بالعكس|في الحقيقة|كنت نقصد|نقصد|عوض|بدلا|بدل|\bبل\b")

# Hors du domaine de Dalila : calcul et culture générale (texte brut en minuscules : la normalisation retire
# les signes = + * / et les accents).
# Une équation exige « = » : « 2 000 m - 3 000 m » reste une fourchette de surface.
_CALCUL = re.compile(r"\d\s*[a-z]\s*(?:[-+*/^]\s*\d+\s*)?=|[-+*/^×÷]\s*\d+\s*=\s*-?\d|"
                     r"\b(combien (?:font|fait)|how much is|what is)\s+\d+\s*[-+*/x×÷^]\s*\d+|"
                     r"\b(équation|equation|résoudre|resoudre|résous|resous|solve|dérivée|derivee|intégrale|integrale|"
                     r"racine carrée|square root|denklem|gleichung)\b|معادلة|حل المعادلة")
_CULTURE = re.compile(r"\b(capitale (de|du|d')|capital of|hauptstadt|başkenti|baskenti|météo|meteo|weather|wetter|"
                      r"hava durumu|recette (de|du|des)|recipe|rezept|tarifi|blague|joke|witz|fıkra|poème|poeme|poem|"
                      r"gedicht|şiir|chanson|football|match de|qui a gagné|who won|horoscope|movie|"
                      r"traduis|translate|übersetze|cevir|çevir)\b|عاصمة|الطقس|طقس|نكتة|وصفة|قصيدة|كرة القدم")


def demande(message: str) -> str | None:
    """Forme demandée : tableau, détail ou synthèse (le tableau l'emporte, puis le détail)."""
    norm = normalize(message)
    if _TABLEAU.search(norm) and not _TABLEAU_EXCLU.search(norm):
        return TABLEAU
    if _DETAIL.search(norm):
        return DETAIL
    if _SYNTHESE.search(norm):
        return SYNTHESE
    return None


def pure(message: str) -> bool:
    """Vrai si le message ne contient qu'une demande de forme (aucun lieu, chiffre ni sujet nouveau)."""
    for mot in re.split(r"[\s\-'’]+", normalize(message)):
        if not mot:
            continue
        if mot in _VIDES or _TABLEAU.search(mot) or _DETAIL.search(mot) or _SYNTHESE.search(mot):
            continue
        if re.fullmatch(r"(?:ب|و|ل|ال)?(?:تفصيل|جدول|ملخص)", mot):
            continue
        return False
    return True


def correction(message: str) -> bool:
    return bool(_CORRECTION_TETE.search(message) or _CORRECTION.search(normalize(message)))


def hors_sujet(message: str) -> bool:
    brut = message.lower()
    return bool(_CALCUL.search(brut) or _CULTURE.search(brut))


# Étapes numérotées dans le texte d'une procédure : « Étapes : 1) … ; 2) … ».
_NUMERO = re.compile(r"(?:^|(?<=[\s;:,.]))(\d{1,2})\)\s+")


def etapes(texte: str | None) -> tuple[list[str], list[str], list[str]]:
    """Sépare un texte de procédure en (lignes avant les étapes, étapes dans l'ordre, lignes après).

    Les étapes peuvent tenir sur une ligne (« Étapes : 1) … ; 2) … ») ou une par ligne (« 1) … » puis « 2) … »).
    Les numéros doivent se suivre à partir de 1 et former au moins deux étapes ; sinon le texte est rendu tel quel,
    ligne par ligne."""
    lignes = [x.strip() for x in (texte or "").splitlines() if x.strip()]
    avant: list[str] = []
    liste: list[str] = []
    apres: list[str] = []
    for ligne in lignes:
        marques = list(_NUMERO.finditer(ligne))
        numeros = [int(m.group(1)) for m in marques]
        attendu = len(liste) + 1
        suite = bool(marques) and not apres and numeros == list(range(attendu, attendu + len(marques)))
        if suite and attendu > 1 and marques[0].start() != 0:
            suite = False  # la liste en cours se poursuit seulement en début de ligne
        if not suite:
            (apres if liste else avant).append(ligne)
            continue
        tete = ligne[:marques[0].start()].strip()
        if tete:
            avant.append(tete)
        for i, m in enumerate(marques):
            fin = marques[i + 1].start() if i + 1 < len(marques) else len(ligne)
            etape = ligne[m.end():fin].strip().rstrip(";,").strip()
            if etape:
                liste.append(etape[0].upper() + etape[1:])
    if len(liste) < 2:
        return lignes, [], []
    return avant, liste, apres
