-- Export phpMyAdmin FICTIF pour les tests de l'import (aucune donnée réelle de l'AFI).
-- Codes de zone 9000xx, noms, acquéreurs, questions et coordonnées sont inventés.
SET SQL_MODE = "NO_AUTO_VALUE_ON_ZERO";
SET time_zone = "+00:00";

CREATE TABLE `zones` (
  `zone_id` int(11) NOT NULL,
  `code_zone` varchar(20) NOT NULL,
  `gouv_id` int(11) DEFAULT NULL,
  `zone_libelle_francais` varchar(255) DEFAULT NULL,
  `zone_libelle_arabe` varchar(255) DEFAULT NULL,
  `zone_lat` varchar(30) DEFAULT NULL,
  `zone_long` varchar(30) DEFAULT NULL,
  `zone_show` tinyint(1) DEFAULT 0,
  `prixunitaire` double DEFAULT NULL,
  `zone_devReg` tinyint(1) DEFAULT NULL,
  `zone_sup_total` double DEFAULT NULL,
  `zone_sup_amenager` double DEFAULT NULL,
  `zone_assainie` tinyint(1) DEFAULT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

INSERT INTO `zones` (`zone_id`, `code_zone`, `gouv_id`, `zone_libelle_francais`, `zone_libelle_arabe`, `zone_lat`, `zone_long`, `zone_show`, `prixunitaire`, `zone_devReg`, `zone_sup_total`, `zone_sup_amenager`, `zone_assainie`) VALUES
(1, '900001', 21, 'ZI FICTIVE ALPHA', 'ألفا التجريبية', '35.805', '10.605', 1, 100, 0, 500000, NULL, 1),
(2, '900002', 5, 'BETA EXTENTION', 'بيتا توسعة', '36.70', '9.20', 1, 30, 1, 300000, NULL, 0),
(3, '900003', 21, 'SOUSSE', 'سوسة', '35.82', '10.63', 1, 0, 0, NULL, 120000, NULL),
(4, '900004', 21, 'ZONE CACHEE', NULL, '35.70', '10.50', 0, 90, 0, NULL, NULL, NULL),
(5, '900005', 99, 'ZONE SANS GOUVERNORAT', NULL, '35.0', '10.0', 1, 50, 0, NULL, NULL, NULL),
(6, '900006', 5, 'GAMMA II', NULL, '36.72', '9.25', 1, 2022, 1, NULL, NULL, NULL);

CREATE TABLE `lots` (
  `LOT_ID` int(11) NOT NULL,
  `ZONE_ID` varchar(20) NOT NULL,
  `LOT_NUM` varchar(60) DEFAULT NULL,
  `LOT_SUP_LOTIS` double DEFAULT NULL,
  `LOT_ETAPE` int(11) DEFAULT NULL,
  `LOT_NATURE` int(11) DEFAULT NULL,
  `LOT_PROMOTEUR` varchar(255) DEFAULT NULL,
  `LOT_CONTRAT_DATE` date DEFAULT NULL,
  `LOT_PROJET` varchar(255) DEFAULT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

INSERT INTO `lots` (`LOT_ID`, `ZONE_ID`, `LOT_NUM`, `LOT_SUP_LOTIS`, `LOT_ETAPE`, `LOT_NATURE`, `LOT_PROMOTEUR`, `LOT_CONTRAT_DATE`, `LOT_PROJET`) VALUES
(101, '900001', '1', 1200, 1, 1, NULL, NULL, NULL),
(102, '900001', '2', 1500, 2, 1, NULL, NULL, NULL),
(103, '900001', '3', 1300, 3, 1, 'SOCIETE FICTIVE D\'ESSAI SARL', '2020-01-15', 'PROJET FICTIF DE TEST'),
(104, '900001', '4', 900, 1, 2, NULL, NULL, NULL),
(105, '900001', '5', 0, 1, 1, NULL, NULL, NULL),
(201, '900002', '10', 2000, 1, 1, NULL, NULL, NULL),
(202, '900002', '11', 2500, 1, 1, NULL, NULL, NULL),
(203, '900002', '12', 3000, 1, 1, '', NULL, NULL),
(204, '900002', '13', 2200, 4, 1, 'AUTRE ACQUEREUR FICTIF', NULL, NULL),
(301, '900003', '1', 800, 1, 1, NULL, NULL, NULL),
(401, '900004', '1', 1000, 1, 1, NULL, NULL, NULL),
(901, '999999', '1', 1000, 1, 1, NULL, NULL, NULL);

CREATE TABLE `lots_kml` (
  `KML_ID` int(11) NOT NULL,
  `ZONE_ID` varchar(20) NOT NULL,
  `LOT_NUM` varchar(60) DEFAULT NULL,
  `LOT_COORDINATES` text DEFAULT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

INSERT INTO `lots_kml` (`KML_ID`, `ZONE_ID`, `LOT_NUM`, `LOT_COORDINATES`) VALUES
(1, '900001', '', '10.600,35.800,0 10.610,35.800,0 10.610,35.810,0 10.600,35.810,0 10.600,35.800,0'),
(2, '900001', '1', '10.601,35.801,0 10.603,35.801,0 10.603,35.803,0 10.601,35.803,0'),
(3, '900001', '3', '10.604,35.801,0 10.606,35.801,0 10.606,35.803,0 10.604,35.803,0'),
(4, '900002', '10', '2.350,48.850,0 2.360,48.850,0 2.360,48.860,0');

CREATE TABLE `zone_commodites` (
  `zc_id` int(11) NOT NULL,
  `code_zone` varchar(20) NOT NULL,
  `com_id` int(11) NOT NULL,
  `zc_distance` double DEFAULT NULL,
  `zc_libelle_francais` varchar(255) DEFAULT NULL,
  `value` varchar(50) DEFAULT NULL,
  `zc_unite` varchar(30) DEFAULT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

INSERT INTO `zone_commodites` (`zc_id`, `code_zone`, `com_id`, `zc_distance`, `zc_libelle_francais`, `value`, `zc_unite`) VALUES
(1, '900001', 2, 12, 'Port fictif', NULL, NULL),
(2, '900001', 6, NULL, NULL, '100', 'Kva/Hec'),
(3, '900002', 1, 80, 'Aéroport fictif', NULL, NULL),
(4, '900002', 7, NULL, NULL, '40', 'm3/j/hec'),
(5, '900002', 8, NULL, NULL, '0', 'bar');

CREATE TABLE `chatbot_connaissances` (
  `id` int(11) NOT NULL,
  `question` text,
  `reponse` text,
  `mots_cles` text,
  `lang` varchar(5) DEFAULT 'fr',
  `actif` tinyint(1) DEFAULT 1
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

INSERT INTO `chatbot_connaissances` (`id`, `question`, `reponse`, `mots_cles`, `lang`, `actif`) VALUES
(1, 'Comment contacter l\'Agence Foncière Industrielle AFI ?', 'Contact de test : téléphone 00 000 000 (numéro fictif).', 'contact, contacter, téléphone, adresse, siège', 'fr', 1),
(2, 'Quelles sont les étapes pour acquérir un lot industriel ?', 'Étapes fictives : 1) dépôt de la demande ; 2) examen par le comité. Frais : 50 DT.\n(Source : site de test, rubrique « Nos services » — www.exemple.tn/services/)', 'étapes, acquisition', 'fr', 1),
(3, 'Comment obtenir une copie conforme du contrat de vente ?', 'Copie conforme du contrat — frais : 15 DT par copie.', 'copie conforme, duplicata', 'fr', 1),
(4, 'Qu''est-ce que l''Agence Foncière Industrielle AFI ?', 'Présentation fictive de l''agence, pour les tests.', 'qu''est-ce que l''afi, présentation', 'fr', 1),
(5, 'Fiche désactivée', 'Ne doit pas être importée.', 'desactivee', 'fr', 0);

CREATE TABLE `chatbot_sources` (
  `id` int(11) NOT NULL,
  `url` varchar(500) NOT NULL,
  `titre` varchar(255) DEFAULT NULL,
  `contenu` longtext,
  `created_at` datetime DEFAULT NULL,
  `updated_at` datetime DEFAULT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

INSERT INTO `chatbot_sources` (`id`, `url`, `titre`, `contenu`, `created_at`, `updated_at`) VALUES
(1, 'https://www.exemple.tn/page-1', 'Page de test', 'Texte de test. Le guichet fictif délivre une attestation fictive en vingt-quatre heures.', '2025-01-01 10:00:00', '2025-06-01 10:00:00'),
(2, 'https://www.exemple.tn/page-1', 'Doublon', 'Doublon ignoré.', NULL, NULL),
(3, 'ftp://exemple.tn/fichier', 'Pas http', NULL, NULL, NULL);

CREATE TABLE `chatbot_logs` (
  `id` int(11) NOT NULL,
  `session_id` varchar(64) DEFAULT NULL,
  `question` text,
  `answer` text,
  `lang` varchar(5) DEFAULT NULL,
  `created_at` datetime DEFAULT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

INSERT INTO `chatbot_logs` (`id`, `session_id`, `question`, `answer`, `lang`, `created_at`) VALUES
(1, 'abc', 'Bonjour, je suis Foulen Fouleni, 22 222 222', 'Réponse fictive', 'fr', '2025-02-01 09:00:00');
