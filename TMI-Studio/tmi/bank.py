"""Unverified Telugu template for the Jagannath Temple mock run.

Every sentence is a draft. Nothing here was retrieved from Tavily, Serper, or Commons
during this build. Publish-ready stays false until the owner attaches real sources.
"""

from __future__ import annotations

TOPIC = "Jagannath Temple, Puri"

# Durations sum to 630 seconds (10 minutes 30 seconds), inside the 10–12 minute brief.
SCENES = [
    {
        "id": "s01",
        "title": "Unverified draft",
        "duration_s": 50,
        "narration": "ఈ చిత్రం ధృవీకరించని ముసాయిదా. ఇందులోని వాక్యాలు ప్రచురణకు సిద్ధంగా లేవు. ఈ పరుగులో మూలాలు సేకరించబడలేదు.",
    },
    {
        "id": "s02",
        "title": "The topic, not a sourced location card",
        "duration_s": 52,
        "narration": "ఈ ముసాయిదా అంశం పూరీలోని జగన్నాథ ఆలయం. పూరీ ఒడిశాలో ఉందని సాధారణంగా చెప్పబడుతుంది. ఈ వాక్యం ఈ పరుగులో ధృవీకరించబడలేదు.",
    },
    {
        "id": "s03",
        "title": "Names people associate with the temple",
        "duration_s": 54,
        "narration": "జగన్నాథుడు, బలభద్రుడు, సుభద్ర — ఈ ముగ్గురిని ఈ ఆలయంతో కలిపి చెప్పడం సాధారణం. ఇది మూలం లేని ముసాయిదా వాక్యం.",
    },
    {
        "id": "s04",
        "title": "Pilgrimage, without a crowd figure",
        "duration_s": 50,
        "narration": "ఈ ఆలయం యాత్రికులు వెళ్లే ప్రదేశంగా విస్తృతంగా ప్రస్తావించబడుతుంది. ఎంతమంది వస్తారో ఈ పరుగు చెప్పదు.",
    },
    {
        "id": "s05",
        "title": "Ratha Yatra, without dates or measurements",
        "duration_s": 52,
        "narration": "రథయాత్రను ఈ ఆలయంతో ముడిపెట్టి చెప్పడం సాధారణం. తేదీలు మరియు రథాల కొలతలు ఇక్కడ లేవు. అవి మూలం లేకుండా రాయబడవు.",
    },
    {
        "id": "s06",
        "title": "What this draft refuses to invent",
        "duration_s": 54,
        "narration": "ఈ ముసాయిదా ఎత్తు, సంవత్సరం, లేదా ఉటంకాలను కల్పించదు. తెలియని విషయం తెలియదు అని మిగులుతుంది.",
    },
    {
        "id": "s07",
        "title": "What a source has to contain",
        "duration_s": 50,
        "narration": "ధృవీకరణ అంటే పేరు, లింకు, మరియు లైసెన్స్ కలిసి ఉండటం. మాక్ అంశానికి అలాంటి మూలం లేదు.",
    },
    {
        "id": "s08",
        "title": "Commons licences are read, not guessed",
        "duration_s": 52,
        "narration": "వికీమీడియా కామన్స్ ఫైళ్లకు వాటి పేజీలో లైసెన్స్ ఉంటుంది. ఆ పేజీని చదవకుండా లైసెన్స్ రాయకూడదు.",
    },
    {
        "id": "s09",
        "title": "The coast, without a distance",
        "duration_s": 54,
        "narration": "పూరీని సముద్రం దగ్గరి పట్టణంగా చెప్పడం సాధారణం. దూరాలు ఈ పరుగులో లేవు.",
    },
    {
        "id": "s10",
        "title": "Daily life was not researched",
        "duration_s": 50,
        "narration": "రోజువారీ జీవితం గురించి ఈ పరుగు పరిశోధన చేయలేదు. అందుకే ఆ భాగం ఖాళీగా ఉంటుంది.",
    },
    {
        "id": "s11",
        "title": "The owner checks sources, and spend",
        "duration_s": 52,
        "narration": "ప్రచురించే ముందు యజమాని మూలాలను తెరిచి చదవాలి. ఆమోదం లేకుండా చెల్లింపు కాల్ వెళ్లదు.",
    },
    {
        "id": "s12",
        "title": "Close",
        "duration_s": 60,
        "narration": "ఇది ట్రెండ్ మింట్ స్టూడియో ముసాయిదా ప్యాకేజీ ముగింపు. ఇది ప్రచురణ-సిద్ధం కాదు.",
    },
]

SHORT_INDEXES = (0, 2, 4, 6, 8, 10)
# Episode 001 used standalone story beats, not a single fixed trim length.
# These mock durations exercise the same 30–60 second contract without pretending
# the placeholder narration is an approved short script.
SHORT_DURATIONS_S = (51, 55, 58, 54, 57, 59)


def total_duration() -> int:
    return sum(scene["duration_s"] for scene in SCENES)


def claims_for(scene: dict) -> list[dict]:
    sentences = [part.strip() for part in scene["narration"].replace("।", ".").split(".") if part.strip()]
    if not sentences:
        sentences = [scene["narration"]]
    return [
        {"text": sentence, "status": "unverified", "source_ids": [], "scene_id": scene["id"]}
        for sentence in sentences
    ]
