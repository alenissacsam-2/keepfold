"""The generator's constants: dataset versions, language forms, the dev seed and the stream keys.

Read by every other module of the package. A new dataset version is added to VERSIONS here and
keeps GEN_VERSION, so every earlier draw stays byte-identical.
"""

GEN_VERSION = 1  # the v1 rng stream key; dataset v2 keeps it so every v1 draw is unchanged
VERSIONS = (1, 2, 3, 4, 5)  # v2 = v1 plus S17 plus S18, each drawing from its own stream;
# v3 = v2 with hand-written code-mixed text in hi-roman and ml-roman (same draws);
# v4 = v3 plus S20 procedural lessons, on its own stream after S18's;
# v5 = v4 with every forget request moved to a session that holds no other fact, so forgetting
# one fact never removes an unrelated answer (same slots, questions and keys as v4)
KINDS17 = ("diet", "budget", "health", "date", "access")
POOL17 = {"diet": "diets", "health": "allergies", "access": "aids"}
# S18 multi-hop: bridge kind -> (pool of bridge entities, pool of the bridge's attribute values)
KINDS18 = {
    "place": ("s18_place", "s18_area"),
    "org": ("s18_org", "s18_hub"),
    "person": ("s18_person", "s18_subject"),
    "venue": ("s18_venue", "s18_gate"),
}
FORMS = ("en", "hi-deva", "hi-roman", "ml-mlym", "ml-roman", "zh-hani")
DEV_SEED = "memlife-v1-dev"
WORLDS_PER_FORM = 4
