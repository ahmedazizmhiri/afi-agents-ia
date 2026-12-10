"""Détection de langue (fr / en / ar / tn) et gabarits de réponse des assistants Marchés publics.

Les gabarits n'introduisent aucun fait : ils encadrent des valeurs calculées par les moteurs. Les libellés des
règles et traces restent en français (langue du référentiel) — mentionné dans les réponses ar/tn.
Gabarits dialectaux à relire par un locuteur natif avant mise en production.
"""
from __future__ import annotations

import re

from ..core.textnorm import normalize, script_counts

_TN_ARAB = re.compile(r"(شنوه|شنيه|برشا|نحب|باش|متاع|فما|قداش|كيفاش|توا|علاش|موش|ياخي|وقتاش|اشنوه|بالله|زاده|نجم)")
_TN_LATN = re.compile(
    r"\b(chnowa|chneya|chnia|ch?nouwa|brabi|barcha|nheb|n7eb|bech|mta3|fama|famma|9adech|9addech|kifech|"
    r"taw|tawa|3lech|mouch|mich|wa9tech|ya3tik|n7ot|emdhi|a3ti|a3tih|khalles|5alles|ballagh|baddel|el marche|"
    r"sa9a|9a3da|ajal)\b")
_ARABIZI_DIGIT = re.compile(r"[a-z][3579][a-z]|\b[3579][a-z]")
# Anglais : mots outils et termes du domaine absents du français (« in » et « on » sont ambigus, exclus).
_EN = re.compile(r"\b(the|what|which|how|is|are|was|for|please|show|me|my|this|that|of|and|with|can|could|"
                 r"would|should|do|does|contract|contracts|threshold|deadline|tender|procurement|next|steps|"
                 r"summary|computers?|delay|progress|penalty|penalties|buy|purchase|prepare|time|elapsed|"
                 r"complete|completed|supplies|critical|management)\b")
_FR = re.compile(r"\b(le|la|les|des|du|de|est|pour|quel|quelle|quels|quelles|un|une|et|marche|marches|avec|"
                 r"sur|dans|ce|cette|je|moi|vous|peux|peut|il|elle|qui|que|sont|au|aux|mon|ma|mes|nous)\b")


def detect(message: str, hint: str | None = None) -> tuple[str, str]:
    """Renvoie (langue, écriture) avec langue ∈ {fr, en, ar, tn} et écriture ∈ {latn, arab}."""
    ar, lat = script_counts(message)
    script = "arab" if ar > lat else "latn"
    if hint in ("fr", "en", "ar", "tn"):
        if hint in ("fr", "en"):
            return hint, "latn"
        return hint, script
    norm = normalize(message)
    if script == "arab":
        return ("tn" if _TN_ARAB.search(norm) else "ar"), "arab"
    if _TN_LATN.search(norm) or _ARABIZI_DIGIT.search(norm):
        return "tn", "latn"
    n_en, n_fr = len(_EN.findall(norm)), len(_FR.findall(norm))
    if n_en >= 2 and n_en > n_fr:
        return "en", "latn"
    return "fr", "latn"


def key(lang: str, script: str) -> str:
    if lang == "tn":
        return "tn_latn" if script == "latn" else "tn"
    return lang if lang in ("fr", "en", "ar") else "fr"


T: dict[str, dict[str, str]] = {
    "fr": {
        "refus": ("Je ne peux pas {action} : cette décision est réservée à l'organe habilité ({organe}). "
                  "Je peux en revanche préparer un projet de document ({projet}) soumis à sa validation."),
        "decision": "Décision = humain habilité.",
        "aide_passation": ("Assistant Passation : je vérifie les seuils de la procédure simplifiée (indiquez la "
                           "catégorie et le montant TTC, ou HT + taux de TVA), la commission compétente, les délais "
                           "de convocation, et je cite les sources juridiques."),
        "aide_suivi": ("Assistant Suivi : donnez une référence de marché (ex. AO-2026-01) pour ses échéances, ou un "
                       "délai avec une date (ex. « règlement définitif après réception définitive du 01/10/2026 »)."),
        "aide_dg": ("Assistant Direction Générale : je résume le portefeuille, les retards, les risques, les "
                    "engagements et paiements, et les décisions attendues — chaque indicateur avec sa base de calcul."),
        "categorie_requise": ("Je ne conclus pas sur le seul intitulé : précisez la catégorie du marché parmi : {liste}."),
        "montant_requis": "Indiquez le montant (TTC, ou HT avec le taux de TVA) pour vérifier le seuil.",
        "seuil": "Montant retenu : {ttc} ({categorie}). {conclusion} Commission : {commission}.",
        "delai": "{libelle} : échéance le {echeance} (alerte : {alerte}).",
        "delai_suspendu": "{libelle} : délai suspendu, échéance non déterminable à ce stade.",
        "marche": "{ref} — {objet} — phase : {phase}.",
        "marche_inconnu": "Marché {ref} introuvable dans votre périmètre.",
        "dg": ("Portefeuille : {n} marché(s). Engagé : {eng} ; payé : {paye} ({taux}). Retards : {nret}. "
               "Risques : {nrisk}. Décisions attendues : {ndec}."),
        "sources": "Sources :",
        "aucune_source": "Aucune source validée trouvée dans le référentiel pour cette question.",
        "conflit": "Contradiction entre sources sur « {cle} » : positions exposées, validation humaine requise.",
        "a_confirmer": "article à confirmer — règle non validée",
        "langue_referentiel": "",
        "avertissements": "Points d'attention :",
        "projet": "Pour préparer un projet ({types}), utilisez « Préparer un projet » : statut « projet — à valider par l'organe habilité ».",
        "projet_cree": ("Projet préparé : « {titre} » (n° {id}) — statut : {statut}. Organe habilité : {organe}. "
                        "Sans valeur décisionnelle tant qu'il n'est pas validé."),
    },
    "ar": {
        "refus": ("لا يمكنني {action}: هذا القرار من صلاحيات الهيكل المؤهل ({organe}). "
                  "يمكنني في المقابل إعداد مشروع وثيقة ({projet}) يُعرض على مصادقته."),
        "decision": "القرار = للإنسان المؤهل.",
        "aide_passation": ("مساعد الإبرام: أتحقق من عتبات الإجراء المبسط (حدد صنف الصفقة والمبلغ باعتبار الأداءات، أو "
                           "دون اعتبار الأداءات مع نسبة الأداء على القيمة المضافة)، واللجنة المختصة، وآجال الدعوة، مع ذكر المصادر."),
        "aide_suivi": "مساعد المتابعة: أعطني مرجع الصفقة (مثال AO-2026-01) لعرض آجالها، أو أجلاً مع تاريخ.",
        "aide_dg": "مساعد الإدارة العامة: ملخص المحفظة والتأخيرات والمخاطر والتعهدات والدفوعات والقرارات المنتظرة.",
        "categorie_requise": "لا أستنتج من العنوان وحده: حدّد صنف الصفقة من بين: {liste}.",
        "montant_requis": "حدّد المبلغ (باعتبار الأداءات، أو دونها مع نسبة الأداء) للتحقق من العتبة.",
        "seuil": "المبلغ المعتمد: {ttc} ({categorie}). {conclusion} اللجنة: {commission}.",
        "delai": "{libelle}: الأجل يوم {echeance} (مستوى التنبيه: {alerte}).",
        "delai_suspendu": "{libelle}: الأجل معلّق، لا يمكن تحديد تاريخ انتهائه حالياً.",
        "marche": "{ref} — {objet} — المرحلة: {phase}.",
        "marche_inconnu": "الصفقة {ref} غير موجودة في نطاق صلاحياتك.",
        "dg": ("المحفظة: {n} صفقة. التعهدات: {eng}؛ الدفوعات: {paye} ({taux}). التأخيرات: {nret}. "
               "المخاطر: {nrisk}. القرارات المنتظرة: {ndec}."),
        "sources": "المصادر:",
        "aucune_source": "لم أجد مصدراً مصادقاً عليه في المرجع لهذا السؤال.",
        "conflit": "تعارض بين المصادر حول « {cle} »: عُرضت المواقف، والمصادقة البشرية مطلوبة.",
        "a_confirmer": "الفصل يُؤكَّد لاحقاً — قاعدة غير مصادق عليها",
        "langue_referentiel": "(تفاصيل القواعد بالفرنسية، لغة المرجع)",
        "avertissements": "نقاط انتباه:",
        "projet": "لإعداد مشروع ({types}) استعمل « إعداد مشروع »: الحالة « مشروع — يُعرض على الهيكل المؤهل ».",
        "projet_cree": "تم إعداد مشروع: « {titre} » (رقم {id}) — الحالة: {statut}. الهيكل المؤهل: {organe}. لا قيمة قرارية له قبل المصادقة.",
    },
    "tn": {
        "refus": ("ما نجمش {action}: القرار هذا متاع الهيكل المؤهل ({organe}). "
                  "أما نجم نحضّرلك مشروع وثيقة ({projet}) تتعرض على المصادقة متاعو."),
        "decision": "القرار = للإنسان المؤهل.",
        "aide_passation": ("مساعد الإبرام: نثبتلك في عتبات الإجراء المبسط (قلّي الصنف والمبلغ TTC، ولا HT مع نسبة TVA)، "
                           "اللجنة المختصة، آجال الدعوة، ونذكرلك المصادر."),
        "aide_suivi": "مساعد المتابعة: عطيني مرجع الصفقة (كيما AO-2026-01) باش نوريك الآجال متاعها، ولا أجل مع تاريخ.",
        "aide_dg": "مساعد الإدارة العامة: نلخصلك المحفظة، التأخيرات، المخاطر، التعهدات والخلاص، والقرارات اللي تستنى.",
        "categorie_requise": "ما نحكمش على العنوان وحدو: قلّي الصنف متاع الصفقة من بين: {liste}.",
        "montant_requis": "قلّي المبلغ (TTC، ولا HT مع نسبة TVA) باش نثبت في العتبة.",
        "seuil": "المبلغ المعتمد: {ttc} ({categorie}). {conclusion} اللجنة: {commission}.",
        "delai": "{libelle}: الأجل نهار {echeance} (التنبيه: {alerte}).",
        "delai_suspendu": "{libelle}: الأجل موقوف، ما نجمش نحدد التاريخ توا.",
        "marche": "{ref} — {objet} — المرحلة: {phase}.",
        "marche_inconnu": "الصفقة {ref} موش موجودة في النطاق متاعك.",
        "dg": ("المحفظة: {n} صفقة. التعهدات: {eng}؛ الخلاص: {paye} ({taux}). التأخيرات: {nret}. "
               "المخاطر: {nrisk}. القرارات اللي تستنى: {ndec}."),
        "sources": "المصادر:",
        "aucune_source": "ما لقيتش مصدر مصادق عليه في المرجع للسؤال هذا.",
        "conflit": "فما تعارض بين المصادر على « {cle} »: عرضت المواقف الكل، ولازم مصادقة بشرية.",
        "a_confirmer": "الفصل يتأكد بعد — قاعدة موش مصادق عليها",
        "langue_referentiel": "(تفاصيل القواعد بالفرنسية، لغة المرجع)",
        "avertissements": "ردّ بالك:",
        "projet": "باش نحضّر مشروع ({types}) استعمل « إعداد مشروع »: الحالة « مشروع — يستنى مصادقة الهيكل المؤهل ».",
        "projet_cree": "حضّرت مشروع: « {titre} » (عدد {id}) — الحالة: {statut}. الهيكل المؤهل: {organe}. ما عندو حتى قيمة قرار قبل المصادقة.",
    },
    "tn_latn": {
        "refus": ("Ma najjemch {action}: el 9rar hetha mta3 el hayke el mo2ahel ({organe}). "
                  "Ama najjem n7adharlek projet ({projet}) yet3radh 3la el validation mte3ou."),
        "decision": "El 9rar = lel insen el mo2ahel.",
        "aide_passation": ("Assistant Passation: nthabbetlek fel seuils mta3 el procédure simplifiée (9olli el catégorie "
                           "wel montant TTC, wala HT m3a taux TVA), el commission, ajal el convocation, w el sources."),
        "aide_suivi": "Assistant Suivi: a3tini référence mta3 el marché (kima AO-2026-01) bech nwarrik el ajal, wala délai m3a date.",
        "aide_dg": "Assistant DG: nlakhkhaslek el portefeuille, el retards, el risques, el engagements wel paiements, wel décisions elli testanna.",
        "categorie_requise": "Ma n7kemch 3al intitulé wa7dou: 9olli el catégorie mta3 el marché men: {liste}.",
        "montant_requis": "9olli el montant (TTC, wala HT m3a taux TVA) bech nthabbet fel seuil.",
        "seuil": "Montant retenu: {ttc} ({categorie}). {conclusion} Commission: {commission}.",
        "delai": "{libelle}: el ajal nhar {echeance} (alerte: {alerte}).",
        "delai_suspendu": "{libelle}: el délai suspendu, ma najjemch n7added el date taw.",
        "marche": "{ref} — {objet} — phase: {phase}.",
        "marche_inconnu": "El marché {ref} mouch mawjoud fel périmètre mte3ek.",
        "dg": ("Portefeuille: {n} marché(s). Engagé: {eng}; khlas: {paye} ({taux}). Retards: {nret}. "
               "Risques: {nrisk}. Décisions elli testanna: {ndec}."),
        "sources": "Sources:",
        "aucune_source": "Ma l9itech source validée fel référentiel lel so2al hetha.",
        "conflit": "Fama contradiction bin les sources 3la « {cle} »: 3radht el positions, lazem validation humaine.",
        "a_confirmer": "article à confirmer — règle non validée",
        "langue_referentiel": "(détails mta3 el règles bel français)",
        "avertissements": "Redd belek:",
        "projet": "Bech n7adher projet ({types}), esta3mel « Préparer un projet »: statut « projet — à valider ».",
        "projet_cree": "7adhart projet: « {titre} » (n° {id}) — statut: {statut}. El hayke el mo2ahel: {organe}. Ma 3andou 7atta 9ima 9rar 9bal el validation.",
    },
}

# Pénalités de retard (note AFI) et plan prévisionnel — gabarits dialectaux à relire par un locuteur natif.
_PENALITES_PLAN: dict[str, dict[str, str]] = {
    "fr": {
        "penalite_regle": ("Pénalités de retard (note AFI) : jours de retard × taux fixé par le marché ({taux}) × "
                           "montant du marché hors TVA, plafonnées à {plafond} % du montant final hors TVA ; "
                           "applicables sans mise en demeure préalable."),
        "penalite_calcul": "Estimation : {montant} — {base}.",
        "penalite_impossible": "Estimation impossible : {base}",
        "penalite_infos": ("Pour une estimation, indiquez le nombre de jours de retard, le taux du marché (ex. 1/1000) "
                           "et le montant du marché HORS TVA — ou une référence de marché (ex. AO-2026-01)."),
        "penalite_ttc": ("La note AFI calcule les pénalités sur le montant HORS TVA : indiquez le montant HT "
                         "(je n'utilise pas le montant TTC)."),
        "plan_synthese": ("Plan prévisionnel {annee} : {n} ligne(s), coût estimé {cout}. En glissement : {g} ; "
                          "à renseigner : {r} ; dans les temps : {d} ; exécution démarrée : {t}."),
        "plan_ligne": "- n° {numero} — {objet} : {statut}, {jours} j (prochain jalon : {jalon}, prévu {prevu})",
        "plan_glissements": "Lignes en glissement :",
        "plan_a_renseigner": "Jalons échus sans avancement enregistré (à renseigner) :",
        "plan_vide": "Aucun plan prévisionnel n'est chargé.",
        "plan_dg": "Plan {annee} : {g} ligne(s) en glissement, {r} à renseigner, sur {n}.",
    },
    "ar": {
        "penalite_regle": ("غرامات التأخير (مذكرة الوكالة): عدد أيام التأخير × النسبة المحددة بالصفقة ({taux}) × "
                           "مبلغ الصفقة دون اعتبار الأداء على القيمة المضافة، على ألا تتجاوز {plafond} % من المبلغ "
                           "النهائي للصفقة دون اعتبار الأداء، وتطبق دون تنبيه مسبق."),
        "penalite_calcul": "التقدير: {montant} — {base}.",
        "penalite_impossible": "لا يمكن التقدير: {base}",
        "penalite_infos": ("للتقدير، حدّد عدد أيام التأخير والنسبة المحددة بالصفقة (مثال 1/1000) ومبلغ الصفقة دون "
                           "اعتبار الأداء على القيمة المضافة، أو مرجع الصفقة (مثال AO-2026-01)."),
        "penalite_ttc": "تحتسب الغرامات على المبلغ دون اعتبار الأداء على القيمة المضافة: حدّد هذا المبلغ.",
        "plan_synthese": ("المخطط التقديري {annee}: {n} صفقة، بكلفة تقديرية {cout}. في تأخير: {g}؛ "
                          "دون معطيات تقدم: {r}؛ في الآجال: {d}؛ انطلق إنجازها: {t}."),
        "plan_ligne": "- عدد {numero} — {objet}: {statut}، {jours} يوماً (المرحلة الموالية: {jalon}، مبرمجة {prevu})",
        "plan_glissements": "الصفقات المتأخرة:",
        "plan_a_renseigner": "مراحل حلّ أجلها دون تسجيل تقدم (يجب التحيين):",
        "plan_vide": "لم يتم تحميل أي مخطط تقديري.",
        "plan_dg": "مخطط {annee}: {g} صفقة متأخرة و{r} دون معطيات تقدم، من جملة {n}.",
    },
    "tn": {
        "penalite_regle": ("خطايا التأخير (مذكرة الوكالة): أيام التأخير × النسبة اللي في الصفقة ({taux}) × مبلغ "
                           "الصفقة بلا TVA، وما تفوتش {plafond} % من المبلغ النهائي بلا TVA، وتتطبق بلا تنبيه مسبق."),
        "penalite_calcul": "التقدير: {montant} — {base}.",
        "penalite_impossible": "ما نجمش نقدّر: {base}",
        "penalite_infos": ("باش نقدّر، قلّي قداش من نهار تأخير، النسبة اللي في الصفقة (كيما 1/1000) ومبلغ الصفقة "
                           "بلا TVA، ولا مرجع الصفقة (كيما AO-2026-01)."),
        "penalite_ttc": "الخطايا تتحسب على المبلغ بلا TVA: عطيني المبلغ HT.",
        "plan_synthese": ("المخطط التقديري {annee}: {n} صفقة، الكلفة {cout}. متأخرين: {g}؛ ناقصين معطيات: {r}؛ "
                          "في الوقت: {d}؛ بداو الخدمة: {t}."),
        "plan_ligne": "- عدد {numero} — {objet}: {statut}، {jours} نهار (المرحلة الجاية: {jalon}، مبرمجة {prevu})",
        "plan_glissements": "الصفقات المتأخرة:",
        "plan_a_renseigner": "مراحل فات وقتها وما تسجل فيها حتى تقدم:",
        "plan_vide": "ما فماش مخطط تقديري محمّل.",
        "plan_dg": "مخطط {annee}: {g} متأخرين و{r} ناقصين معطيات، من {n}.",
    },
    "tn_latn": {
        "penalite_regle": ("Khtaya el ta2khir (note AFI): ayyem el ta2khir × el taux elli fel marché ({taux}) × "
                           "montant el marché HT, w ma tfoutech {plafond} % mel montant final HT; tetetba9 bla "
                           "mise en demeure."),
        "penalite_calcul": "Estimation: {montant} — {base}.",
        "penalite_impossible": "Ma najjemch n9adder: {base}",
        "penalite_infos": ("Bech n9adder, 9olli 9addech men nhar ta2khir, el taux mta3 el marché (kima 1/1000) w "
                           "el montant HT — wala référence mta3 el marché (kima AO-2026-01)."),
        "penalite_ttc": "El khtaya tet7seb 3al montant HT: a3tini el montant HT.",
        "plan_synthese": ("Plan prévisionnel {annee}: {n} ligne(s), coût {cout}. En glissement: {g}; "
                          "à renseigner: {r}; fel wa9t: {d}; bdew el khedma: {t}."),
        "plan_ligne": "- n° {numero} — {objet}: {statut}, {jours} j (jalon jay: {jalon}, prévu {prevu})",
        "plan_glissements": "Lignes en glissement:",
        "plan_a_renseigner": "Jalons fetou w ma tsajjel 7atta avancement:",
        "plan_vide": "Ma fama 7atta plan prévisionnel chargé.",
        "plan_dg": "Plan {annee}: {g} en glissement, {r} à renseigner, men {n}.",
    },
}
for _k, _v in _PENALITES_PLAN.items():
    T[_k].update(_v)

STATUTS_PLAN = {
    "fr": {"termine": "exécution démarrée", "en_glissement": "en glissement", "non_renseigne": "à renseigner",
           "dans_les_temps": "dans les temps"},
    "ar": {"termine": "انطلق الإنجاز", "en_glissement": "في تأخير", "non_renseigne": "دون معطيات تقدم",
           "dans_les_temps": "في الآجال"},
    "tn": {"termine": "بدات الخدمة", "en_glissement": "متأخرة", "non_renseigne": "ناقصة معطيات",
           "dans_les_temps": "في الوقت"},
    "tn_latn": {"termine": "bdet el khedma", "en_glissement": "en glissement", "non_renseigne": "à renseigner",
                "dans_les_temps": "fel wa9t"},
}

ACTIONS_LIBELLES = {
    "fr": None,  # libellé français fourni par le garde-fou
    "ar": {
        "eliminer_offre": "استبعاد عرض", "attribuer_marche": "إسناد صفقة", "approuver_signer": "المصادقة أو الإمضاء",
        "notifier": "التبليغ", "payer": "التعهد بالدفع أو صرفه", "changer_regle": "تغيير قاعدة قانونية",
    },
    "tn": {
        "eliminer_offre": "نستبعد عرض", "attribuer_marche": "نعطي صفقة", "approuver_signer": "نصادق ولا نمضي",
        "notifier": "نبلّغ", "payer": "نخلّص ولا نأذن بالخلاص", "changer_regle": "نبدّل قاعدة قانونية",
    },
    "tn_latn": {
        "eliminer_offre": "na7i offre", "attribuer_marche": "na3ti marché", "approuver_signer": "nsadda9 wala nemdhi",
        "notifier": "nballagh", "payer": "nkhalles wala n2ordonnanci paiement", "changer_regle": "nbaddel règle juridique",
    },
}

ALERTES = {
    "fr": {"rappel": "rappel", "echeance": "échéance aujourd'hui", "depassement": "dépassement",
           "escalade": "escalade", "dans_les_delais": "dans les délais", "suspendu": "suspendu", None: "—"},
    "ar": {"rappel": "تذكير", "echeance": "الأجل اليوم", "depassement": "تجاوز", "escalade": "تصعيد",
           "dans_les_delais": "في الآجال", "suspendu": "معلّق", None: "—"},
    "tn": {"rappel": "تذكير", "echeance": "الأجل اليوم", "depassement": "فات الأجل", "escalade": "تصعيد",
           "dans_les_delais": "في الوقت", "suspendu": "موقوف", None: "—"},
    "tn_latn": {"rappel": "rappel", "echeance": "el ajal lyoum", "depassement": "fet el ajal", "escalade": "escalade",
                "dans_les_delais": "fel wa9t", "suspendu": "suspendu", None: "—"},
}


# Anglais et échanges suivis (contexte, étapes, avancement, synthèse DG) : voir i18n_conversation.py
from .i18n_conversation import (ACTIONS_EN, ALERTES_EN, CONVERSATION, STATUTS_PLAN_EN,  # noqa: E402
                                T_EN)

T["en"] = dict(T_EN)
for _k, _v in CONVERSATION.items():
    T[_k].update(_v)
STATUTS_PLAN["en"] = STATUTS_PLAN_EN
ACTIONS_LIBELLES["en"] = ACTIONS_EN
ALERTES["en"] = ALERTES_EN
