"""Requêtes Cypher prêtes à l'emploi + schéma du graphe pour le GraphRAG (text-to-Cypher).

Les requêtes nommées couvrent les questions fréquentes de Bruno : rapides, gratuites,
sûres (paramétrées). Le text-to-Cypher par LLM n'est utilisé qu'en dernier recours,
en lecture seule (voir api/graphrag.py).
"""

SCHEMA = """
Nœuds (clé) — les 9 concepts du kit + le vocabulaire de Bruno + les documents :
  Client(id, nom, type)            Chantier(id, ville, client)     Devis(numero, date, montant_ht, tva_pct, statut, mention_rge, source)
  Ouvrage(id, libelle, quantite, devis)   Commercial(nom)          Categorie(nom)
  ProduitBruno(libelle, prix_vente_ht, prix_achat_ht)              Produit(ref, categorie, designation, uw, temps_pose_h, source)
  Fournisseur(id, accord_actif, remise_pct, date_fin_accord)       Accord(id, fournisseur, actif, remise_pct, date_fin, source)
  AliasFournisseur(alias)   Regle(code, categorie, condition, seuil, tva_pct, majoration_pose_pct, mention, source)
  Pose(id, date, equipe, ouvrage, heures_prevues, heures_reelles)   Facture(numero, date, total_ht, mention)
  DevisPDF(fichier, numero, total_ht, tva_pct)   PreDevis(id, statut, total_ht)   Anomalie(id, source, type, message)
Relations :
  (Client)-[:A_POUR_CHANTIER]->(Chantier)   (Devis)-[:CHIFFRE]->(Chantier)   (Pose)-[:SUR]->(Chantier)
  (Chantier)-[:CONTIENT]->(Ouvrage)   (Devis)-[:DETAILLE {quantite}]->(Ouvrage)-[:EST_UN]->(ProduitBruno)
  (ProduitBruno)-[:CORRESPOND_A {confiance, a_valider}]->(Produit)-[:APPARTIENT_A]->(Categorie)<-[:S_APPLIQUE_A]-(Regle)
  (Fournisseur)-[:A_NEGOCIE]->(Accord)   (Commercial)-[:VALIDE|REJETTE]->(PreDevis)
  (ProduitBruno)-[:ACHETE_CHEZ]->(AliasFournisseur)-[:EST]->(Fournisseur)   (Produit)-[:FOURNI_PAR]->(Fournisseur)
  (Produit)-[:ELIGIBLE|NON_ELIGIBLE|SOUMIS_A {raison}]->(Regle)   (Devis)-[:ENFREINT {message}]->(Regle)
  (Facture)-[:EMISE_PAR]->(AliasFournisseur|Fournisseur)   (Facture)-[:FACTURE {quantite, pu_ht}]->(ProduitBruno)
  (DevisPDF)-[:VERSION_DE]->(Devis)   (DevisPDF)-[:POUR]->(Client)   (Pose)-[:INSTALLE]->(ProduitBruno)
  (PreDevis)-[:POUR]->(Client)   (PreDevis)-[:PROPOSE {quantite, tva_pct}]->(ProduitBruno)   (PreDevis)-[:APPLIQUE]->(Regle)
  (Anomalie)-[:CONCERNE]->(Devis|Facture)
Valeurs : Devis.statut in [signe, envoye, relance, en_attente, perdu, a_refaire, inconnu] ; Client.type in [particulier, professionnel, collectivite]
"""

NOMMEES = {
    "vue_client": """
        MATCH (c:Client) WHERE toLower(c.nom) CONTAINS toLower($nom)
        OPTIONAL MATCH (c)-[:A_POUR_CHANTIER]->(ch)<-[:CHIFFRE]-(d:Devis)
        OPTIONAL MATCH (d)-[e:ENFREINT]->(r:Regle)
        RETURN c.nom AS client, c.type AS type, d.numero AS devis, d.statut AS statut,
               d.montant_ht AS montant_ht, d.tva_pct AS tva, collect(DISTINCT e.message) AS regles_enfreintes
        ORDER BY devis LIMIT 50""",
    "chaine_produit": """
        MATCH (pb:ProduitBruno) WHERE toLower(pb.libelle) CONTAINS toLower($produit)
        OPTIONAL MATCH (pb)-[c:CORRESPOND_A]->(p:Produit)
        OPTIONAL MATCH (p)-[:FOURNI_PAR]->(f:Fournisseur)
        OPTIONAL MATCH (f)-[:A_NEGOCIE]->(acc:Accord)
        OPTIONAL MATCH (p)-[e:ELIGIBLE|NON_ELIGIBLE|SOUMIS_A]->(r:Regle)
        OPTIONAL MATCH (pb)-[:ACHETE_CHEZ]->(a:AliasFournisseur)
        RETURN pb.libelle AS produit_bruno, p.ref AS ref, c.confiance AS confiance, f.id AS fournisseur_officiel,
               acc.remise_pct AS remise_pct, acc.date_fin AS fin_accord, a.alias AS achete_chez, type(e) AS rge,
               r.code AS regle, e.raison AS raison, r.source AS source_regle, p.source AS source_produit""",
    "achats_hors_accord": """
        MATCH (fa:Facture)-[l:FACTURE]->(pb:ProduitBruno)-[:CORRESPOND_A]->(p:Produit)-[:FOURNI_PAR]->(f:Fournisseur)
        MATCH (fa)-[:EMISE_PAR]->(em)
        OPTIONAL MATCH (em)-[:EST]->(reel:Fournisseur)
        WITH fa, l, pb, p, f, coalesce(reel.id, em.id, em.alias) AS vendeur
        WHERE vendeur <> f.id AND f.accord_actif
        RETURN fa.numero AS facture, pb.libelle AS produit, vendeur, f.id AS fournisseur_avec_accord,
               f.remise_pct AS remise_perdue_pct, round(l.quantite * l.pu_ht * f.remise_pct / 100, 2) AS manque_a_gagner
        ORDER BY manque_a_gagner DESC""",
    "devis_a_risque": """
        MATCH (d:Devis)-[e:ENFREINT]->(r:Regle)
        MATCH (d)-[:CHIFFRE]->(:Chantier)<-[:A_POUR_CHANTIER]-(c:Client)
        RETURN d.numero AS devis, c.nom AS client, d.statut AS statut, d.tva_pct AS tva,
               collect(e.message) AS problemes ORDER BY size(problemes) DESC, devis LIMIT 50""",
    "voisinage": """
        MATCH (n) WHERE (n:Devis AND n.numero = $id) OR (n:Client AND n.nom = $id) OR (n:Facture AND n.numero = $id)
                     OR (n:ProduitBruno AND n.libelle = $id) OR (n:Produit AND n.ref = $id)
        MATCH p = (n)-[*1..2]-(m) WHERE NOT m:Anomalie
        WITH p LIMIT 150
        UNWIND relationships(p) AS r
        WITH DISTINCT r
        RETURN elementId(startNode(r)) AS source, labels(startNode(r))[0] AS source_label,
               coalesce(startNode(r).nom, startNode(r).numero, startNode(r).libelle, startNode(r).ref,
                        startNode(r).code, startNode(r).ville, startNode(r).alias, toString(startNode(r).id)) AS source_nom,
               elementId(endNode(r)) AS cible, labels(endNode(r))[0] AS cible_label,
               coalesce(endNode(r).nom, endNode(r).numero, endNode(r).libelle, endNode(r).ref,
                        endNode(r).code, endNode(r).ville, endNode(r).alias, toString(endNode(r).id)) AS cible_nom,
               type(r) AS type""",
}
