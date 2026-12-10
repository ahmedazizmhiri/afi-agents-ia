"""Lexiques multilingues de Dalila (8 langues + arabizi).

Toutes les entrées sont normalisées au chargement (minuscules, sans accents, arabe unifié). Les synonymes
« appris » sont ajoutés dynamiquement depuis l'ontologie (apprentissage contrôlé) — voir nlu.Lexicon.

⚠ Les formulations dialectales (tn, dz, ly) sont une première base à faire relire par des locuteurs natifs.
"""
from __future__ import annotations

# ---------------------------------------------------------------------------------------------------------
# Gouvernorats : (code, nom_fr, nom_ar, nom_en, lat, lon, variantes)
# ---------------------------------------------------------------------------------------------------------
GOUVERNORATS = [
    ("tunis", "Tunis", "تونس", "Tunis", 36.806, 10.181, ["tounes", "tunis"]),
    ("ariana", "Ariana", "أريانة", "Ariana", 36.866, 10.193, ["aryana", "ariana"]),
    ("ben_arous", "Ben Arous", "بن عروس", "Ben Arous", 36.753, 10.218, ["ben arous", "benarous", "bin arous", "ben 3rous", "bin 3rous"]),
    ("manouba", "Manouba", "منوبة", "Manouba", 36.808, 10.097, ["mannouba", "manouba", "mnouba"]),
    ("nabeul", "Nabeul", "نابل", "Nabeul", 36.456, 10.737, ["nabel", "nabeul", "cap bon", "cap-bon", "الوطن القبلي"]),
    ("zaghouan", "Zaghouan", "زغوان", "Zaghouan", 36.402, 10.143, ["zaghwan", "zaghouan", "zaghouene"]),
    ("bizerte", "Bizerte", "بنزرت", "Bizerte", 37.274, 9.873, ["bizerta", "benzart", "binzart", "bizerte", "bnzrt"]),
    ("beja", "Béja", "باجة", "Beja", 36.725, 9.182, ["beja", "baja", "bja"]),
    ("jendouba", "Jendouba", "جندوبة", "Jendouba", 36.501, 8.780, ["jandouba", "jendouba", "jendouba"]),
    ("kef", "Le Kef", "الكاف", "El Kef", 36.174, 8.704, ["kef", "el kef", "le kef", "lkef", "kaf"]),
    ("siliana", "Siliana", "سليانة", "Siliana", 36.085, 9.371, ["siliana", "slyana", "sliana"]),
    ("sousse", "Sousse", "سوسة", "Sousse", 35.825, 10.636, ["sousse", "susa", "soussa", "sousa", "sus"]),
    ("monastir", "Monastir", "المنستير", "Monastir", 35.778, 10.826, ["monastir", "mistir", "mestir", "monastır"]),
    ("mahdia", "Mahdia", "المهدية", "Mahdia", 35.504, 11.062, ["mahdia", "mehdia", "mahdiya"]),
    ("sfax", "Sfax", "صفاقس", "Sfax", 34.740, 10.760, ["sfax", "sfaks", "safakes", "sfa9es", "sfakes"]),
    ("kairouan", "Kairouan", "القيروان", "Kairouan", 35.678, 10.096, ["kairouan", "9irwan", "qairouan", "kairawan", "kirwan", "9airouan"]),
    ("kasserine", "Kasserine", "القصرين", "Kasserine", 35.167, 8.836, ["kasserine", "gasrine", "9asrine", "kasrine", "gassrine"]),
    ("sidi_bouzid", "Sidi Bouzid", "سيدي بوزيد", "Sidi Bouzid", 35.038, 9.484, ["sidi bouzid", "sidibouzid", "sidi bouzaid", "sidi bouzid"]),
    ("gabes", "Gabès", "قابس", "Gabes", 33.881, 10.098, ["gabes", "9abes", "gabis", "qabes", "gabès"]),
    ("medenine", "Médenine", "مدنين", "Medenine", 33.354, 10.505, ["medenine", "mednine", "mednin", "mdenine"]),
    ("tataouine", "Tataouine", "تطاوين", "Tataouine", 32.929, 10.451, ["tataouine", "tatawin", "tataouin"]),
    ("gafsa", "Gafsa", "قفصة", "Gafsa", 34.425, 8.784, ["gafsa", "9afsa", "qafsa"]),
    ("tozeur", "Tozeur", "توزر", "Tozeur", 33.919, 8.134, ["tozeur", "touzer", "tuzer"]),
    ("kebili", "Kébili", "قبلي", "Kebili", 33.705, 8.969, ["kebili", "9bili", "gbelli", "kbili", "gbili"]),
]

# ---------------------------------------------------------------------------------------------------------
# Commodités (15) : code -> (libellé fr, synonymes toutes langues)
# ---------------------------------------------------------------------------------------------------------
COMMODITES = {
    "port": ("Port", ["port", "portuaire", "harbour", "harbor", "seaport", "ميناء", "مرفا", "المينا", "marsa", "mina", "el port", "lport", "l port", "hafen", "liman", "limani", "limana", "limanina", "limanda"]),
    "aeroport": ("Aéroport", ["aeroport", "airport", "مطار", "المطار", "matar", "mattar", "l'aeroport", "laeroport", "flughafen", "havalimani", "havaalani", "havalimanina"]),
    "autoroute": ("Autoroute", ["autoroute", "highway", "motorway", "freeway", "طريق سيارة", "الطريق السيارة", "الاوتوروت", "autostrad", "otoroute", "l'autoroute", "lautoroute", "autobahn", "otoyol", "otoyola"]),
    "gare": ("Gare ferroviaire", ["gare", "train", "railway", "rail", "train station", "ferroviaire", "قطار", "محطة قطار", "السكة", "التران", "sekka", "lgare", "el gare", "tran", "bahnhof", "bahn", "tren", "gar", "gara", "demiryolu", "istasyon"]),
    "gaz": ("Gaz naturel", ["gaz", "gaz naturel", "gas", "natural gas", "غاز", "الغاز", "erdgas", "dogalgaz", "dogal gaz"]),
    "fibre": ("Fibre optique", ["fibre", "fibre optique", "fiber", "fibre optic", "internet", "الياف", "انترنت", "glasfaser", "fiber optik"]),
    "assainissement": ("Assainissement", ["assainissement", "sewage", "sanitation", "تطهير", "الصرف الصحي", "abwasser", "kanalizasyon"]),
    "eau": ("Eau potable", ["eau", "eau potable", "water", "ماء", "الماء", "wasser", "su"]),
    "electricite": ("Électricité moyenne tension", ["electricite", "electricity", "power", "moyenne tension", "كهرباء", "الضوء", "strom", "elektrik"]),
    "station_epuration": ("Station d'épuration", ["station d'epuration", "step", "wastewater treatment", "محطة تطهير", "klaranlage", "aritma"]),
    "voirie": ("Voirie interne", ["voirie", "routes internes", "roads", "طرقات", "strassen"]),
    "eclairage": ("Éclairage public", ["eclairage", "lighting", "انارة", "beleuchtung", "aydinlatma"]),
    "transport": ("Transport en commun", ["transport", "bus", "public transport", "نقل", "louage", "nakl", "nahverkehr", "toplu tasima"]),
    "protection_civile": ("Protection civile", ["protection civile", "pompiers", "fire station", "حماية مدنية", "feuerwehr", "itfaiye"]),
    "telecom": ("Télécommunications", ["telecom", "telephone fixe", "telecommunications", "اتصالات", "telekom"]),
}

# Distance maximale (km) retenue quand l'investisseur demande d'être « proche de » (paramètre explicable)
PROXIMITE_KM = {"port": 25.0, "aeroport": 30.0, "autoroute": 10.0, "gare": 10.0}

PROXIMITE_MOTS = ["proche", "pres", "a cote", "a proximite", "proximite", "pas loin", "near", "close to", "close",
                  "nearby", "next to", "قريب", "قريبه", "بجانب", "قرب", "9rib", "qrib", "grib", "9rayeb", "9oddem",
                  "nahe", "in der nahe", "nah", "yakin", "yakininda", "yakın"]

# ---------------------------------------------------------------------------------------------------------
# Secteurs d'activité : code -> (libellé fr, synonymes)
# ---------------------------------------------------------------------------------------------------------
SECTEURS = {
    "agroalimentaire": ("Agroalimentaire", ["agroalimentaire", "agro alimentaire", "agro-alimentaire", "agro", "alimentaire", "food", "food processing", "agri-food", "agrifood", "conserverie", "poisson", "poissons", "produits de la mer", "سمك", "الأسماك", "7out", "huilerie", "huile d'olive", "biscuiterie", "laiterie", "dairy", "olive oil", "صناعات غذائية", "غذائي", "غذائية", "تعليب", "زيت زيتون", "ghidhaeya", "ghidha2i", "ghidha2iya", "makla", "lebensmittel", "nahrungsmittel", "gida", "gıda", "zeytinyagi"]),
    "textile": ("Textile et habillement", ["textile", "confection", "habillement", "couture", "vetements", "clothing", "garment", "garments", "apparel", "نسيج", "ملابس", "خياطة", "khiata", "khyata", "hwayej", "textil", "bekleidung", "tekstil", "konfeksiyon", "giyim"]),
    "mecanique": ("Industries mécaniques", ["mecanique", "pieces auto", "pieces automobiles", "automobile", "automotive", "car parts", "auto parts", "mecanique generale", "ميكانيك", "قطع غيار", "pieces de rechange", "kfz", "autoteile", "maschinenbau", "otomotiv", "yedek parca", "makine"]),
    "electrique": ("Industries électriques et électroniques", ["electronique", "electrique", "cablage", "cables", "composants", "electronics", "electrical", "wiring", "الكترونيك", "كهربائية", "كوابل", "elektronik", "elektrik", "kablo"]),
    "plastique": ("Plasturgie", ["plastique", "plastic", "plastics", "injection plastique", "بلاستيك", "plastik", "kunststoff"]),
    "chimie": ("Industries chimiques", ["chimie", "chimique", "chemical", "chemicals", "peinture", "peintures", "detergents", "engrais", "fertilizer", "كيمياء", "كيميائية", "دهن", "اسمدة", "chemie", "kimya", "boya"]),
    "pharmaceutique": ("Industrie pharmaceutique", ["pharmaceutique", "medicaments", "pharma", "pharmaceutical", "drugs", "medicine", "ادوية", "دواء", "pharmazie", "arzneimittel", "ilac", "ilaç"]),
    "logistique": ("Logistique et entreposage", ["logistique", "entrepot", "entreposage", "stockage", "depot", "warehouse", "logistics", "storage", "distribution", "مخزن", "تخزين", "لوجستيك", "dépôt", "lager", "logistik", "depo", "lojistik"]),
    "materiaux": ("Matériaux de construction", ["materiaux de construction", "briques", "ciment", "carrelage", "marbre", "construction materials", "bricks", "cement", "tiles", "مواد بناء", "ياجور", "اسمنت", "mawed bina", "baustoffe", "insaat malzemeleri"]),
    "metallurgie": ("Métallurgie et fonderie", ["metallurgie", "fonderie", "acier", "aluminium", "charpente metallique", "steel", "foundry", "metal", "حديد", "معادن", "مسبك", "giesserei", "stahl", "dokum", "celik"]),
    "emballage": ("Emballage", ["emballage", "carton", "packaging", "cardboard", "تغليف", "كرتون", "verpackung", "ambalaj", "karton"]),
    "bois": ("Bois et ameublement", ["menuiserie", "bois", "meubles", "ameublement", "furniture", "wood", "woodwork", "اثاث", "خشب", "نجارة", "mobilier", "mobel", "holz", "mobilya", "ahsap"]),
    "cuir": ("Cuir et chaussures", ["cuir", "chaussures", "maroquinerie", "tannerie", "leather", "shoes", "footwear", "جلود", "احذية", "sabbat", "leder", "schuhe", "deri", "ayakkabi"]),
    "recyclage": ("Recyclage", ["recyclage", "recycling", "dechets", "waste", "رسكلة", "تدوير", "نفايات", "geri donusum", "atik"]),
    "tic": ("Services informatiques", ["informatique", "logiciel", "centre d'appel", "software", "call center", "it services", "data center", "برمجيات", "اعلامية", "yazilim", "bilisim"]),
}

# ---------------------------------------------------------------------------------------------------------
# Intentions : code -> mots-clés (toutes langues)
# ---------------------------------------------------------------------------------------------------------
INTENTS = {
    "search": ["terrain", "terrains", "lot", "lots", "parcelle", "parcelles", "foncier", "acheter", "achat", "superficie", "surface", "zone industrielle", "implanter", "m'implanter", "usine", "local industriel",
               "land", "plot", "plots", "site", "industrial zone", "industrial land", "factory", "buy", "purchase",
               "ارض", "قطعة", "قطعه", "مقسم", "مقاسم", "منطقة صناعية", "منطقه صناعيه", "شراء", "نشري", "مساحة", "مساحه", "مصنع",
               "9at3a", "9a3a", "ar9a", "ardh", "ard", "nchri", "nechri", "nichri", "bech nchri", "nheb nchri", "manta9a", "mante9a", "mantqa", "sina3iya", "sna3iya", "lot", "dar", "terrain",
               "9et3a", "gat3a", "nishri", "nebi nishri",
               "grundstuck", "grundstueck", "grundstucke", "gewerbegrundstuck", "parzelle", "flache", "industriegebiet", "gewerbegebiet", "kaufen",
               "arsa", "arsalar", "parsel", "arazi", "sanayi bolgesi", "osb", "satin almak", "fabrika", "almak"],
    "compare": ["compare", "comparer", "comparaison", "versus", "vs", "difference", "lequel", "laquelle", "mieux",
                "compare", "comparison", "which is better", "better",
                "قارن", "مقارنة", "مقارنه", "الفرق", "افضل", "احسن",
                "9aren", "a9ren", "9arenli", "chkoun a7sen", "chnowa el far9", "far9", "a7sen", "a7san", "khir",
                "vergleich", "vergleichen", "unterschied", "besser",
                "karsilastir", "kiyasla", "fark", "hangisi"],
    "procedure": ["procedure", "procedures", "lwra9", "el wra9", "wra9", "lawra9", "الوراق", "lwra9 lazmin", "demarche", "demarches", "dossier", "pieces", "documents", "papiers", "formalites", "etapes",
                  "procedure", "steps", "documents", "paperwork", "requirements", "how to apply",
                  "اجراءات", "اجراء", "وثائق", "ملف", "خطوات", "الاوراق",
                  "ewra9", "wra9", "lwra9", "dossier", "chnowa lazem", "chnia lazem", "kifech na3mel", "kifeh na3mel", "kifach ndir", "kifash ndir", "demarche",
                  "verfahren", "antrag", "unterlagen", "formalitaten", "schritte",
                  "prosedur", "islem", "belge", "belgeler", "evrak", "basvuru"],
    "compatibility": ["autorise", "autorisee", "autorises", "interdit", "interdite", "permis", "compatible", "compatibilite", "puis-je installer", "puis je installer", "est-ce possible", "accepte",
                      "allowed", "permitted", "can i set up", "can i build", "compatible", "forbidden", "prohibited",
                      "مسموح", "ممنوع", "يسمح", "يجوز", "نجم نحط",
                      "najem n7ot", "najjem n7ot", "najem na3mel", "mesmou7", "masmou7", "mamnou3", "yjouz", "n9der ndir", "nigder ndir",
                      "erlaubt", "zulassig", "verboten", "darf ich",
                      "izin", "izinli", "yasak", "uygun mu", "kurabilir miyim"],
    "incentives": ["avantage", "avantages", "aide", "aides", "incitation", "incitations", "prime", "primes", "subvention", "developpement regional", "apii", "exoneration", "fiscal", "fiscaux",
                   "incentive", "incentives", "benefit", "benefits", "subsidy", "grant", "tax", "regional development",
                   "امتيازات", "امتياز", "حوافز", "منحة", "منحه", "دعم", "تنمية جهوية", "تنميه جهويه", "اعفاء",
                   "mezaya", "imtiyazat", "7awafez", "minha", "da3m", "avantage", "l'aide",
                   "forderung", "vorteile", "anreize", "zuschuss", "subvention",
                   "tesvik", "avantaj", "hibe", "destek", "vergi"],
    "orientation": ["organisme", "qui contacter", "a qui m'adresser", "a qui", "interlocuteur", "fipa", "apia", "tia", "guichet",
                    "who should i contact", "which agency", "agency", "who handles",
                    "اي هيكل", "من اتصل", "الجهة", "شكون نكلم", "وين نمشي",
                    "chkoun nkallem", "win nemchi", "chkoun ykhdem", "anahi el idara", "chkoun lazem",
                    "wer ist zustandig", "behorde", "ansprechpartner",
                    "hangi kurum", "kime basvur", "kurum"],
    "study": ["etude", "etude de projet", "business plan", "faisabilite", "rapport pdf", "monter mon projet",
              "study", "project study", "feasibility", "business plan",
              "دراسة", "دراسه", "دراسة مشروع", "دراسه مشروع",
              "dirasa", "etude", "dirasset", "nadhem machrou3i",
              "projektstudie", "machbarkeit", "studie",
              "proje calismasi", "fizibilite", "etut"],
    "auction": ["enchere", "encheres", "enchers", "encher", "vente aux encheres", "vente aux enchers", "adjudication", "auction", "auctions", "بتة", "بتات", "مزاد", "batta", "lbatta", "versteigerung", "auktion", "ihale", "acik artirma", "muzayede"],
    "greeting": ["bonjour", "salut", "bonsoir", "hello", "hi", "hey", "good morning", "salam", "aslema", "3aslema", "asslema", "ahla", "ahlan", "marhba", "مرحبا", "السلام عليكم", "سلام", "عسلامة", "اهلا", "hallo", "guten tag", "servus", "merhaba", "selam", "wesh", "sbah el khir", "saba7 el khir"],
    "thanks": ["merci", "thanks", "thank you", "شكرا", "يعطيك الصحة", "ya3tik saha", "y3aychek", "aychek", "barak allahou fik", "sa77a", "danke", "tesekkurler", "sagol"],
    "contact": ["parler a un agent", "parler a quelqu'un", "conseiller", "humain", "telephone", "rendez-vous", "contacter l'afi", "contact",
                "human", "talk to someone", "speak to an agent", "call",
                "نكلم", "موظف", "اتصال", "موعد",
                "nkallem 7ad", "nheb nkallem", "rendez vous", "noumrou", "numero",
                "mitarbeiter", "kontakt", "temsilci", "iletisim"],
    "help": ["aide-moi", "aidez-moi", "aide moi", "aidez moi", "besoin d'aide", "j'ai besoin d'aide", "a l'aide", "de l'aide",
             "que sais-tu faire", "que peux-tu faire", "comment ca marche", "mode d'emploi",
             "help", "help me", "i need help", "what can you do", "how does it work",
             "ماذا يمكنك", "مساعدة", "ساعدني", "عاوني", "عاونيني", "شنوة تنجم تعمل",
             "chnowa tnajem ta3mel", "chnia tnajem", "3aweni", "3awenni", "3awnini", "sa3edni", "sa3dini",
             "hilfe", "was kannst du", "ne yapabilirsin", "yardim", "yardim et"],
    # Demande explicite de la fiche d'une zone nommée (sinon une zone citée seule donne aussi sa fiche)
    # Liste des zones qui proposent des lots (bouton « Zones disponibles ? » de l'ancien assistant de l'AFI)
    # Présentation de l'AFI (« c'est quoi l'AFI ? ») : fiche validée de la base de connaissances si elle existe
    "about": ["c'est quoi l'afi", "cest quoi l'afi", "c'est quoi afi", "cest quoi afi", "cest qoui afi", "c koi l'afi",
              "qu'est ce que l'afi", "qu'est-ce que l'afi", "presentation de l'afi", "presentation afi", "what is afi",
              "what is the afi", "what does afi do", "ما هي الوكالة العقارية الصناعية", "شنوة الوكالة العقارية الصناعية",
              "chnowa l'afi", "chnia l'afi", "was ist die afi", "was ist afi", "afi nedir"],
    # Lot dans une zone de développement régional (« zone subventionnée ») : critère de recherche, pas une intention
    "zdr": ["zone subventionnee", "zones subventionnees", "zone subventionne", "zone subventionner", "zones subventions",
            "zone subvention", "lot subventionne", "lot subventionner", "lots subventionnes", "terrain subventionne",
            "terrain subvention", "terain subvention", "zone de developpement regional", "zones de developpement regional",
            "regional development zone", "regional development area", "منطقة تنمية جهوية", "مناطق التنمية الجهوية",
            "منطقة مدعمة", "zone mda3ma", "regionalfordergebiet", "bolgesel kalkinma bolgesi"],
    "zones_list": ["zones disponibles", "prix des lots", "prix lots", "les prix des lots", "prix des terrains",
                   "اسعار المقاسم", "اسعار المقسم", "lot prices", "plot prices", "zone disponible", "zones dispo", "les zones disponibles", "liste des zones",
                   "liste zones", "zones industrielles disponibles", "available zones", "available industrial zones",
                   "list of zones", "zones list", "المناطق المتاحة", "المناطق المتوفرة", "المناطق الصناعية المتاحة",
                   "قائمة المناطق", "zones mawjoudin", "les zones mawjoudin", "verfugbare zonen", "liste der zonen",
                   "mevcut bolgeler", "bolge listesi"],
    "zone_info": ["fiche", "fiche de la zone", "fiche zone", "infos", "informations", "informations sur", "renseignements",
                  "presentation", "details", "parle-moi de", "parle moi de",
                  "tell me about", "information about", "details about", "overview",
                  "معلومات", "معلومات عن", "تفاصيل", "بطاقة", "ma3loumat", "a3tini ma3loumat", "7kili 3la", "ehkili 3la",
                  "informationen", "steckbrief", "erzahl mir von", "bilgi", "hakkinda", "bilgi ver"],
    "cheapest": ["moins cher", "moins chers", "le moins cher", "pas cher", "bon marche", "cheapest", "cheap", "lowest price", "ارخص", "رخيص", "arkhas", "rkhis", "erkhes", "billig", "gunstig", "gunstigste", "en ucuz", "ucuz"],
    "how": ["comment", "comment participer", "comment faire", "participer", "how", "how to", "how do i", "كيف", "كيفاش", "kifech", "kifeh", "kifach", "kifash", "wie", "nasil", "nasıl"],
    "why": ["pourquoi", "why", "علاش", "لماذا", "3lech", "3lach", "3leh", "warum", "neden"],
    "cancel": ["annuler", "stop", "arreter", "cancel", "quit", "الغاء", "ايقاف", "bara", "khalli", "baraka", "abbrechen", "iptal"],
    "status": ["mes demandes", "etat de ma demande", "ma demande", "suivi de demande", "my requests", "my application", "طلبي", "talabi", "meine antrage", "basvurum"],
}

# ---------------------------------------------------------------------------------------------------------
# Services AFI (8 procédures obligatoires) : code -> synonymes
# ---------------------------------------------------------------------------------------------------------
SERVICES = {
    "ACQ": ["acquisition", "acquerir", "achat d'un lot", "acheter un lot", "buy a plot", "acquire", "acquisition of a plot", "اقتناء", "شراء مقسم", "chra", "nchri lot", "na5ou ma9sem", "nechri ma9sem", "nchri ma9sem", "chri ma9sem", "na5ou lot", "erwerb", "grundstuckserwerb", "satin alma", "edinim"],
    "ENCH": ["vente aux encheres", "vente aux enchers", "enchere", "encheres", "adjudication", "auction", "بتة", "مزاد", "batta", "versteigerung", "ihale", "acik artirma"],
    "ATT_FONC": ["attestation de situation fonciere", "situation fonciere", "land status certificate", "شهادة في الوضعية العقارية", "الوضعية العقارية", "chhada 3a9aria", "grundbuchauszug", "tapu durum belgesi"],
    "ATT_HYPO": ["attestation d'insertion d'hypotheque", "insertion d'hypotheque", "hypotheque", "mortgage registration", "mortgage", "رهن", "ترسيم رهن", "rahn", "hypothek", "ipotek"],
    "ATT_MAIN": ["mainlevee", "attestation de mainlevee", "levee d'hypotheque", "mortgage release", "release of mortgage", "رفع الرهن", "رفع اليد", "raf3 rahn", "loschung", "ipotek kaldirma", "fek"],
    "ACTE": ["acte de precision", "contrat final", "contrat definitif", "acte definitif", "final contract", "deed", "عقد نهائي", "عقد تدقيق", "contrat", "3a9d", "kaufvertrag", "nihai sozlesme", "tapu"],
    "AUT_VENTE": ["autorisation de vente", "revendre", "vendre mon lot", "authorization to sell", "permission to sell", "resell", "ترخيص بيع", "ترخيص في البيع", "nbi3", "verkaufsgenehmigung", "satis izni"],
    "COPIE": ["copie conforme", "copie certifiee", "certified copy", "true copy", "نسخة مطابقة", "نسخه مطابقه", "copie", "beglaubigte kopie", "onayli suret"],
}

# ---------------------------------------------------------------------------------------------------------
# Marqueurs de langue / dialecte
# ---------------------------------------------------------------------------------------------------------
STOPWORDS = {
    "fr": {"le", "la", "les", "un", "une", "des", "je", "j'ai", "veux", "voudrais", "cherche", "pour", "avec", "dans", "est", "et", "du", "de", "quel", "quelle", "quels", "pres", "mon", "ma", "mes", "vous", "pouvez", "comment", "combien", "sont", "il", "y", "a", "au", "aux", "en", "sur", "que", "qui", "pas", "bonjour", "merci"},
    "en": {"the", "a", "an", "i", "want", "need", "looking", "for", "with", "in", "is", "and", "of", "to", "which", "what", "near", "my", "you", "can", "how", "much", "are", "there", "do", "does", "please", "hello", "thanks", "plot", "land", "buy"},
    "de": {"ich", "der", "die", "das", "und", "ein", "eine", "einen", "suche", "mochte", "fur", "mit", "in", "ist", "nicht", "wie", "viel", "kann", "welche", "nahe", "grundstuck", "hallo", "danke", "bitte", "zu", "von", "im", "am"},
    "tr": {"ve", "bir", "icin", "ben", "istiyorum", "ariyorum", "nerede", "fiyat", "ne", "kadar", "nasil", "mi", "mu", "var", "bu", "ile", "yakin", "arsa", "merhaba", "tesekkurler", "lutfen", "hangi", "olan"},
}

# Marqueurs dialectaux en arabizi (écriture latine)
ARABIZI_MARKERS = {
    "tn": {"nheb", "n7eb", "n7ebb", "nhebb", "chnowa", "chnoua", "chnia", "chniya", "barcha", "brabi", "ya3tik", "kifech", "kifeh", "9adech", "9addech", "famma", "fama", "mta3", "mte3", "bech", "bich", "taw", "tawa", "9rib", "lel", "fel", "w", "ena", "enti", "inti", "chkoun", "3lech", "aslema", "3aslema", "behi", "mrigel", "yezzi", "na3mel", "tnajem", "najem", "ma3andich", "manich", "barra", "zeda", "9a3ed", "ki", "fi", "wala", "walla", "chbih", "3andi", "3andek", "lazem", "ken", "mouch", "mich", "hedha", "hedhi", "chwaya", "yesser", "flous", "malyoun", "malayen", "dinar", "a7sen", "khir", "9at3a", "9a3a", "sa77a", "y3aychek", "chneya"},
    "dz": {"wesh", "rani", "raki", "bezzaf", "bzaf", "kifach", "chhal", "ch7al", "dork", "drk", "nhabb", "ta3", "khoya", "nqder", "n9der", "tlga", "nsib", "kayen", "makach", "wach", "bghit", "sahbi", "hadi", "hadak", "ki", "3la", "lazem", "derwek", "mlih", "saha"},
    "ly": {"nbi", "nbbi", "tbi", "shn", "shinu", "shni", "halba", "wajid", "bahi", "gadesh", "gaddesh", "kifash", "hni", "hnaya", "tawwa", "taw", "lhni", "gat3a", "nigder", "tigder", "zay", "ya3ni", "mta3", "lbarah", "jaw", "shbi", "mahu"},
}

# Marqueurs dialectaux en écriture arabe
ARABIC_DIALECT_MARKERS = {
    "tn": {"شنوة", "شنوه", "شنية", "شنيه", "برشا", "برشة", "نحب", "باش", "متاع", "فما", "قداش", "كيفاش", "توا", "تو", "ياسر", "بالحق", "موش", "مش", "هاذي", "هاذا", "علاش", "شكون", "نجم", "تنجم", "عسلامة", "يعطيك", "بحذا", "قريب", "ملّا", "زادة", "زاده", "فلوس", "ماعنديش", "يزي"},
    "dz": {"واش", "بزاف", "راني", "راك", "شحال", "دروك", "درك", "نحوس", "كاين", "ماكانش", "بصح", "خويا", "صاحبي", "نقدر", "تاع", "هادي", "هداك", "مليح", "كيراك"},
    "ly": {"نبي", "نبيه", "تبي", "شن", "شنو", "شني", "هلبة", "هلبه", "واجد", "باهي", "قداش", "غادي", "هني", "هنا", "توة", "توه", "نقدر", "تقدر", "زي", "مافيش", "شبي", "لاباس"},
    # Arabe standard : uniquement des marqueurs peu employés à l'oral maghrébin
    "ar": {"اريد", "أريد", "ماذا", "لماذا", "اين", "أين", "هل", "التي", "الذي", "كيف", "يمكن", "يمكنني", "ابحث", "أبحث", "أود", "نود", "لدي", "لديكم", "سوف", "ليس", "فضلك", "حضرتكم", "ينبغي", "توجد", "هناك"},
}

# Mots courants à ne jamais proposer comme candidats à l'apprentissage
COMMON_WORDS = set().union(*STOPWORDS.values(), *ARABIZI_MARKERS.values(), *ARABIC_DIALECT_MARKERS.values()) | {
    "m2", "dt", "tnd", "dinars", "dinar", "km", "ha", "zone", "zones", "lot", "lots", "terrain", "oui", "non", "yes", "no", "ok", "d'accord",
}
