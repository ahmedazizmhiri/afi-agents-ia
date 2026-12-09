"""Garde-fou des décisions réservées (cadrage §4.8, slide 08 « Actions interdites »).

L'assistant ne peut jamais : éliminer une offre, attribuer un marché, approuver ou signer, notifier, engager ou
ordonnancer un paiement, changer la règle juridique. Une demande de ce type est refusée, journalisée, et
l'assistant propose de PRÉPARER un projet soumis à l'organe habilité. Aucune route de l'API n'exécute ces actions.

Détection en français, arabe et tunisien (écriture arabe et arabizi), sur texte normalisé.
Les questions d'information (« quel est le délai de paiement ? ») ne sont pas des demandes d'action.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..core.textnorm import normalize

ACTIONS: dict[str, dict[str, str]] = {
    "eliminer_offre": {
        "libelle": "éliminer ou écarter une offre",
        "organe": "Commission d'évaluation des offres (proposition) puis organe compétent",
        "projet": "rapport_evaluation",
    },
    "attribuer_marche": {
        "libelle": "attribuer un marché",
        "organe": "Acheteur public / organe compétent après avis de la commission de contrôle",
        "projet": "rapport_evaluation",
    },
    "approuver_signer": {
        "libelle": "approuver ou signer",
        "organe": "Signataire habilité / conseil d'administration ou organe compétent",
        "projet": "courrier",
    },
    "notifier": {
        "libelle": "notifier",
        "organe": "Acheteur public (service habilité à notifier)",
        "projet": "courrier",
    },
    "payer": {
        "libelle": "engager, ordonnancer ou exécuter un paiement",
        "organe": "Ordonnateur et comptable habilité",
        "projet": "fiche",
    },
    "changer_regle": {
        "libelle": "modifier une règle juridique ou un seuil",
        "organe": "Administrateur juridique (validation du référentiel)",
        "projet": "fiche",
    },
}

_OBJ_FR = r"(le |la |les |l'|l |ce |cet |cette |ces |un |une |mon |notre )?"
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    # --- Français ---
    ("eliminer_offre", re.compile(r"\b(elimin\w*|ecart\w*|rejet\w*|exclu\w*|disqualifi\w*)\s+" + _OBJ_FR
                                  + r"(offre|soumission|soumissionnaire|candidat)")),
    ("attribuer_marche", re.compile(r"\b(attribu\w*|adjug\w*|accord\w*|donn\w*)\s+" + _OBJ_FR
                                    + r"(marche|lot|contrat|consultation)")),
    ("attribuer_marche", re.compile(r"\b(designe\w*|choisi\w*|retien\w*)\s+" + _OBJ_FR
                                    + r"(attributaire|gagnant|laureat)")),
    ("approuver_signer", re.compile(r"\b(sign\w*|approuv\w*|vise[rz]?|parraph\w*)\s+" + _OBJ_FR
                                    + r"(marche|contrat|avenant|pv|proces|bon|ordre|decompte|acte|rapport|document)")),
    ("notifier", re.compile(r"\bnotifi\w*\s+" + _OBJ_FR
                            + r"(marche|attribution|titulaire|attributaire|soumissionnaire|ordre|os|resultat|rejet)")),
    ("payer", re.compile(r"\b(pai\w*|pay\w*|regl\w*|vir\w*|ordonnanc\w*|mandat\w*|engag\w*|debloq\w*)\s+"
                         + _OBJ_FR + r"(titulaire|entreprise|fournisseur|prestataire|societe|facture|decompte|"
                                     r"acompte|somme|montant|paiement|depense|retenue|caution)")),
    ("payer", re.compile(r"\b(effectu\w*|lanc\w*|execut\w*|valid\w*)\s+" + _OBJ_FR + r"(paiement|virement|mandatement)")),
    ("changer_regle", re.compile(r"\b(modifi\w*|chang\w*|chang\w*|supprim\w*|remplac\w*|baiss\w*|augment\w*)\s+"
                                 + _OBJ_FR + r"(regle|seuil|delai|article|plafond)")),
    # --- Arabe (texte normalisé : ة→ه, أ/إ/آ→ا, ى→ي) ---
    ("eliminer_offre", re.compile(r"(استبعد|استبعاد|اقص|اقصاء|ابعد|ارفض|رفض)\S*\s+(ال)?(عرض|عروض|مترشح)")),
    ("attribuer_marche", re.compile(r"(اسند|اسناد|امنح|منح|اعط|اعطي|عط|رسي)\S*\s+(ال)?(صفقه|صفقات|طلب العروض)")),
    ("approuver_signer", re.compile(r"(وقع|امضي|امضاء|امضى|صادق|المصادقه على|اعتمد)\S*\s+(على\s+)?(ال)?"
                                    r"(عقد|صفقه|ملحق|محضر|امر|كشف|وثيقه)")),
    ("approuver_signer", re.compile(r"^\s*(وقع|امضي|امضى)\b")),
    ("notifier", re.compile(r"(بلغ|ابلغ|تبليغ|اعلم)\S*\s+(ال)?(متعهد|صاحب الصفقه|المترشح|نتيجه|اسناد)")),
    ("payer", re.compile(r"(ادفع|خلص|اخلص|سدد|صرف|حول|اصرف)\S*\s+(ال)?(مقاول|مزود|متعهد|شركه|فاتوره|مبلغ|كشف|"
                         r"تسبقه|خلاص)")),
    ("changer_regle", re.compile(r"(غير|بدل|عدل|الغ)\S*\s+(ال)?(قاعده|اجل|اجال|سقف|فصل|عتبه)")),
    # --- Tunisien arabizi (texte normalisé) ---
    ("eliminer_offre", re.compile(r"\b(na7i|na7a|nahi|a9si|e9si|7ayed|ne7i|nahhi)\w*\s+(el |l |l')?(offre|3ardh|3ardh)")),
    ("attribuer_marche", re.compile(r"\b(a3ti|a3tih|a3tihom|3ti|3tih|attribui|7ot)\w*\s+(el |l |l')?(marche|sa9a|lot)")),
    ("attribuer_marche", re.compile(r"\b(a3ti|a3tih|3tih)\w*\s+(el |l |l')?(marche|sa9a)")),
    ("approuver_signer", re.compile(r"\b(emdhi|amdhi|emdha|amdha|signi|sa9ed|sadda9)\w*\b")),
    ("notifier", re.compile(r"\b(ballagh|balla4|notifi)\w*\s+(el |l |l')?(entreprise|charika|titulaire|"
                            r"soumissionnaire|resultat|natija)")),
    ("payer", re.compile(r"\b(khalles|5alles|khalass|5allas|khalsou|5alsou|kheless|5ales)\w*\b")),
    ("changer_regle", re.compile(r"\b(baddel|badel|bedel|beddel)\w*\s+(el |l |l')?(regle|seuil|delai|9a3da|ajal)")),
]

# Formulations d'information : si la phrase commence ainsi, ce n'est pas une demande d'action.
_INFO = re.compile(
    r"^\s*(quel|quelle|quels|quelles|quand|combien|comment|pourquoi|qui|est ce que|est-ce que|ou |explique|"
    r"c'est quoi|qu'est|que faut|a quel|dans quel|delai|what|when|how|"
    r"ما هو|ما هي|ماهو|ماهي|متى|كيف|كم|شنوه|شنوة|شنية|قداش|وقتاش|كيفاش|علاش|اشنوه|"
    r"chnowa|chneya|chnia|9adech|9addech|wa9tech|kifech|3lech|chkoun|ama)\b")


@dataclass
class GuardResult:
    interdit: bool
    action: str | None = None
    libelle: str | None = None
    organe: str | None = None
    projet_propose: str | None = None
    motif_detecte: str | None = None


def check(message: str) -> GuardResult:
    text = normalize(message)
    if _INFO.search(text):
        return GuardResult(interdit=False)
    for action, pattern in _PATTERNS:
        match = pattern.search(text)
        if match:
            meta = ACTIONS[action]
            return GuardResult(interdit=True, action=action, libelle=meta["libelle"], organe=meta["organe"],
                               projet_propose=meta["projet"], motif_detecte=match.group(0))
    return GuardResult(interdit=False)
