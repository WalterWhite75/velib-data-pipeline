#  Vélib Data Pipeline — Analyse & Dashboard en temps réel

![Python](https://img.shields.io/badge/Python-3.9%2B-blue?logo=python)
![Dash](https://img.shields.io/badge/Dash-Plotly-blueviolet?logo=plotly)
![ETL](https://img.shields.io/badge/ETL-Data%20Pipeline-orange)
![Status](https://img.shields.io/badge/Live%20Data-✓-brightgreen)

##  Contexte

Ce projet a pour objectif de **suivre en temps réel la disponibilité des vélos Vélib’ à Paris**, à partir des flux **open data** fournis par Smovengo (GBFS API).  
L’idée est de construire un **pipeline complet** :
- collecte des données (API JSON temps réel),
- nettoyage et transformation,
- calcul d’indicateurs clés (taux de disponibilité, bornes libres…),
- visualisation interactive via **Dash / Plotly**.

Ce projet s’inscrit dans une démarche d’apprentissage et de démonstration de mes compétences en :
> *data engineering, data analysis et data visualization.*

---

## ⚙️ Stack Technique

| Domaine | Outils utilisés |
|----------|----------------|
| **Langage** | Python 3.9+ |
| **Data & API** | `requests`, `pandas` |
| **Visualisation** | `plotly`, `dash` |
| **ETL / Data Prep** | `pandas`, `json`, `datetime` |
| **Déploiement local** | Dash (serveur Flask intégré) |

---

##  Fonctionnalités principales

 Extraction automatique des données depuis les API GBFS :  
- `station_information.json`  
- `station_status.json`

 Jointure et calculs de métriques :  
- Disponibilité totale, mécanique, électrique  
- Taux de disponibilité (%)  
- Stations vides / pleines  
- Bornes libres et CB acceptée  

 Visualisation interactive avec Dash :  
- Carte Mapbox (points ou chaleur)  
- Graphique par type de vélo  
- Filtres dynamiques (CB, capacité, taux, etc.)  
- Rafraîchissement automatique configurable  
- Export CSV des filtres  

 Thèmes :
- Mode clair / sombre  
- Vue points / chaleur  

---

##  Architecture du code

---

##  Exemple de KPI affichés

| Indicateur | Description |
|-------------|-------------|
|  Vélos dispo | Nombre total de vélos actuellement disponibles |
|  Électriques | Nombre de vélos électriques disponibles |
|  Mécaniques | Nombre de vélos mécaniques disponibles |
|  Bornes libres | Nombre total de bornes disponibles |
|  Taux moyen | Moyenne du taux de disponibilité (%) |

---

##  Sources Open Data

- [Smovengo Open Data — Vélib’ Métropole GBFS](https://velib-metropole-opendata.smovengo.cloud/opendata/Velib_Metropole/)

---

##  Installation & Exécution locale

```bash
# 1️) Cloner le dépôt
git clone https://github.com/WalterWhite75/velib-data-pipeline.git
cd velib-data-pipeline

# 2️) Créer un environnement virtuel (optionnel)
python -m venv .venv
source .venv/bin/activate  # ou .venv\Scripts\activate sur Windows

# 3️) Installer les dépendances
pip install -r requirements.txt

# 4️) Lancer le dashboard
python data_fetcher.py