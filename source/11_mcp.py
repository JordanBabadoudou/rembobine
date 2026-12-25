# ---------------------------------------------------------------- branchement pour les IA (MCP)

VERSIONS = ["2026-07-28", "2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
CONSIGNES = ("Rembobine contrôle ce que tu changes vraiment dans les fichiers de l'utilisateur. AVANT de modifier un "
             "dossier surveillé, appelle commencer avec la demande de l'utilisateur mot pour mot et les permis les plus "
             "étroits possible. APRÈS, appelle verifier. Ne dis jamais que c'est fait avant d'avoir reçu VÉRIFIÉ. "
             "En cas de DÉPASSEMENT, appelle corriger puis revérifie, ou explique ce qui reste.")
PERMIS_AIDE = ("Ce que la demande autorise à changer, le plus étroit possible. Exemples : \"budget.xlsx#Budget!B2\", "
               "\"budget.xlsx#Budget!B2:B5\", \"notes.txt#L3-L5\", \"lettre.docx#P2\", \"rapport.txt\" (créer ou modifier), "
               "\"photos/*\", \"supprimer:vieux.txt\". Un renommage demande supprimer:ancien et nouveau.")
OUTILS = [
    {"name": "commencer", "title": "Commencer une tâche",
     "description": "À appeler avant de toucher aux fichiers. Note la demande et ce qui a le droit de changer. Renvoie le numéro de tâche.",
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["dossier", "demande", "permis"], "properties": {
         "dossier": {"type": "string", "description": "Chemin complet du dossier surveillé."},
         "demande": {"type": "string", "description": "La demande de l'utilisateur, mot pour mot."},
         "permis": {"type": "array", "minItems": 1, "items": {"type": "string"}, "description": PERMIS_AIDE},
         "repetition": {"type": "boolean", "description": "Vrai si l'utilisateur veut voir avant que ses fichiers changent : tu travailles alors sur une copie."}}},
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
    {"name": "verifier", "title": "Vérifier avant de dire que c'est fait",
     "description": "Compare ce qui a vraiment changé avec ce qui était permis : cellule par cellule pour Excel, ligne par ligne pour le texte. "
                    "À appeler avant de répondre à l'utilisateur.",
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["tache"], "properties": {
         "tache": {"type": "integer"},
         "permis": {"type": "array", "items": {"type": "string"},
                    "description": "Seulement si la tâche n'en a pas encore. " + PERMIS_AIDE}}},
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
    {"name": "corriger", "title": "Remettre ce qui dépasse",
     "description": "Remet seulement tes changements non permis et garde les permis. Annulable par l'utilisateur.",
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["tache"], "properties": {
         "tache": {"type": "integer"},
         "elements": {"type": "array", "items": {"type": "string"},
                      "description": "Identifiants donnés par verifier. Vide : tous les dépassements."}}},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
]


