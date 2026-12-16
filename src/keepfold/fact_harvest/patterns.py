"""The patterns Tier 0 reads a turn with: guards, templates, style orders, quit phrases.

Data only: compiled expressions and word sets, grouped by the clause rule that uses them. A
change here changes what the owner's chats are read for, so `keepfold eval harvest-facts` and
tests/fixtures/harvest_*.json are the check."""

from __future__ import annotations

import re

__all__ = (
    "MAX_WORDS",
    "PROJECT_WORDS",
    "STYLE",
    "_ADV",
    "_AND",
    "_BLOCKQUOTE",
    "_CAN",
    "_CHAT_NOUN",
    "_CLAUSE",
    "_CLOSED_V",
    "_CODE",
    "_CUT",
    "_DATE",
    "_DECIDE_MORE",
    "_DEICTIC",
    "_DIET",
    "_HABIT",
    "_HAVE_BAD",
    "_HAVE_NOUN",
    "_HYPO",
    "_IF",
    "_IM",
    "_IMPER",
    "_IVE",
    "_JOKE",
    "_KIN",
    "_LEAD",
    "_LIFE",
    "_META",
    "_MONTH",
    "_MYK",
    "_MYX",
    "_NEGS",
    "_NOUN",
    "_NOW",
    "_ONE_OFF",
    "_ONE_TH",
    "_OTHER",
    "_PAST_IRR",
    "_PLACE",
    "_PLEASE",
    "_POINT",
    "_PROJECT",
    "_QUIT",
    "_QUOTED",
    "_REACTION",
    "_REL",
    "_ROLE",
    "_ROLES",
    "_ROUTE",
    "_SENTENCE",
    "_SKILL",
    "_STOPV",
    "_STOPV_NEG",
    "_STYLE",
    "_STYLE_V",
    "_TASKN",
    "_TEMPLATES",
    "_THAT",
    "_TRAIL",
    "_TRAIT",
    "_VAGUE",
    "_VERBS",
    "_WE",
)


_CODE = re.compile(r"```.*?(?:```|\Z)|`[^`\n]*`", re.DOTALL)
_BLOCKQUOTE = re.compile(r"^[ \t]*>.*$", re.MULTILINE)
_QUOTED = re.compile(r"\"[^\"\n]*\"|“[^”\n]*”")
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\s*\n\s*")
_CLAUSE = re.compile(r"[,;:]\s+|\s+[-\u2013\u2014]\s+")
# a whole turn: a roleplay or a hypothetical set up for the assistant
_ROLE = re.compile(
    r"\b(?:you are|you're|youre|act as|acting as|pretend|role-?play|play the role|"
    r"in character|let's play)\b",
    re.IGNORECASE,
)
_HYPO = re.compile(
    r"\b(?:imagine|suppose|supposing|let's say|lets say|hypothetical(?:ly)?|"
    r"what if|if i were|if i was|picture (?:a|this|yourself|me)|a world where|"
    r"in a story|for a story|my character)\b",
    re.IGNORECASE,
)
# a sentence: a condition or a passing state
_IF = re.compile(
    r"\b(?:if|unless|assume|assuming|would|wish|whether|agar|agr|maan lo|maano|"
    r"socho|farz karo|enkil|enkilum|aayirunnenkil)\b",
    re.IGNORECASE,
)
_NOW = re.compile(
    r"\b(?:today|tonight|right now|at the moment|this morning|this afternoon|"
    r"this evening|yesterday|this week|tomorrow|yet|aaj|abhi|kal|ippo|ippol|innu|"
    r"innale)\b",
    re.IGNORECASE,
)
# a clause: a request to the assistant
_META = re.compile(
    r"\b(?:i want you to|i need you to|i'd like you to|can you|could you|"
    r"will you|please|help me|tell me|kya|kaun|kahan|kab|kaise|kyun|kyu|kitna|"
    r"konsa|enthu|entha|evide|eppol|aaru|engane|ethu|enthina)\b",
    re.IGNORECASE,
)
# a clause that is an order to the assistant ("Rewrite this paragraph"), not a statement
_IMPER = re.compile(
    r"(?:(?:please|pls|plz|and|so)\s+)*(?:rewrite|make|shorten|summari[sz]e|trim|"
    r"fix|"
    r"check|explain|write|add|remove|change|convert|translate|format|improve|"
    r"simplify|expand|edit|review|draft|give|show|list|generate|create|redo|"
    r"rephrase|reword|proofread|polish|tighten|revise|update|refactor)\b",
    re.IGNORECASE,
)
_LEAD = (
    r"(?:(?:and|so|also|but|btw|actually|honestly|well|oh|fwiw|anyway|ok|okay|yeah|yes|"
    r"no|plus|since|because|though|although|while|fyi|tbh|ngl|imo|personally|frankly|"
    r"basically|now|currently|nowadays|these days)\s+)*"
)
_IM = r"(?:i'm|im|i am)"
_IVE = r"i(?:'ve| have)?"  # "I moved", "I've moved", "I have moved"
_ADV = (
    r"(?:(?:usually|mostly|always|often|normally|generally|really|also|still|just|"
    r"recently|finally|regularly|typically|sometimes|occasionally|mainly|primarily|"
    r"personally|actually|honestly|definitely|totally|absolutely|truly) )?"
)  # not in the fact
_VERBS = r"eat|drink|smoke|drive|speak|like|love|hate|dislike|own|play|watch|wear|cook"
_DIET = (
    r"vegetarian|vegan|pescatarian|left-handed|right-handed|colou?r ?blind|"
    r"lactose intolerant|gluten intolerant|ambidextrous"
)
_KIN = (
    r"(?:dog|cat|pupp(?:y|ies)|kitten|parrot|rabbit|hamster|turtle|son|daughter|brother|"
    r"sister|kid|child|twin)s?|children"
)
_REL = r"elder|younger|older|big|little|baby|eldest|youngest|half|step|identical"
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"
_DATE = rf"\d{{1,2}}(?:st|nd|rd|th)? {_MONTH}|{_MONTH} \d{{1,2}}(?:st|nd|rd|th)?"
_PLACE = r"(?-i:[A-Z])[\w.'-]*(?: (?-i:[A-Z])[\w.'-]*)*"  # capitalised words: a place's name
# A trait the owner can say of themself ("I'm pretty shy"); an adjective outside it ("I'm
# tired", "I'm lost") is a passing state and gives nothing
_TRAIT = (
    r"shy|introverted|extroverted|extraverted|ambitious|disciplined|organi[sz]ed|lazy|"
    r"competitive|outgoing|quiet|stubborn|forgetful|punctual|messy|reserved|talkative|"
    r"self-taught|bilingual|multilingual|ambidextrous|diabetic|asthmatic|short-sighted"
)
_ROLES = (
    r"coordinator|head|lead|captain|president|secretary|treasurer|representative|rep|"
    r"convener|organi[sz]er|founder|owner|monitor|topper|youngest|eldest|oldest"
)
_SKILL = (
    r"weak|good|bad|strong|terrible|great|poor|decent|fluent|comfortable|experienced|"
    r"proficient|new|rusty|hopeless|average"
)
_HAVE_NOUN = (
    r"streaks?|projects?|internships?|certifications?|backlogs?|offers?|siblings?|"
    r"interviews?|exams?|papers?"
)
# A verb that says what the owner does in their life; any other base verb needs a habit
# word in the clause (`_HABIT`), and `_STOPV` (the chat's own verbs) never counts
_LIFE = frozenset(
    (
        "code enjoy revise learn teach tutor mentor practise practice volunteer follow cycle "
        "collect "
        "bake "
        "paint draw sketch sing dance swim hike trek travel commute walk run jog lift train "
        "meditate "
        "journal blog garden knit read sleep wake skip avoid host organise organize attend join "
        "take "
        "do hold maintain lead manage rent share speak freelance intern climb surf skate fish sail "
        "know "
        "camp donate fast pray sew crochet farm raise grow brew roast grill exercise stretch "
        "compete "
        "debate listen stream game bike ride row"
    ).split()
)
_PAST_IRR = frozenset(
    (
        "got had did went saw made took gave found left kept felt thought bought sold ran wrote "
        "came "
        "told said knew began broke chose drove ate fell flew heard held lost met paid sat slept "
        "spoke spent stood taught threw understood won woke wore cried"
    ).split()
)
_STOPV = (
    frozenset(
        (
            "need want think guess mean hope wonder believe feel see get understand remember "
            "forget ask "
            "tell say mind care matter mention wish expect suppose imagine agree disagree trust "
            "recall "
            "realize realise try plan intend will would can could should must might may shall am "
            "is are "
            "was were be been being have has had just also still really let"
        ).split()
    )
    | _PAST_IRR
)
# the verbs a template of its own handles: no open template takes them up again when that one
# turned the object down; a negation still takes them ("I don't live in a hostel")
_CLOSED_V = frozenset(
    "like love hate prefer use live work study eat drink smoke drive speak play "
    "watch wear cook own move switch have".split()
)
_STOPV_NEG = _STOPV - {"have", "has", "had"}
_HABIT = re.compile(
    r"\b(?:usually|mostly|always|often|normally|generally|daily|weekly|nightly|"
    r"everyday|regularly|typically|every (?:day|night|morning|evening|week|weekend|"
    r"month|sunday|monday|tuesday|wednesday|thursday|friday|saturday)|each "
    r"(?:day|night|morning|evening)|on (?:weekends|weekdays|sundays|saturdays|"
    r"mondays)|most (?:days|nights|mornings|evenings)|weekends)\b",
    re.IGNORECASE,
)
# a guard for "my <noun> is ..." (`_MYK`) and for what follows "is" (`_MYX`)
_MYK = frozenset(
    (
        "problem question issue issues error errors code query queries script bug doubt doubts "
        "concern answer idea thought point suggestion request task assignment homework output "
        "result results file function program notebook model dataset table column data internet "
        "wifi "
        "battery head mind brain stomach day week morning evening night weekend mood life cousin "
        "uncle aunt grandma grandpa grandmother grandfather mentor teacher professor senior junior "
        "bro sis relative ex buddy mate roommate flatmate landlord lead password pin otp passcode "
        "key "
        "token secret aadhaar aadhar pan ssn cvv card account ifsc upi phone mobile number email "
        "address roll passport licence license id friend friends"
    ).split()
)
_MYX = frozenset(
    (
        "not so very too really quite just still always getting going taking acting being slow "
        "dead "
        "broken down stuck frozen hanging crashing failing throwing returning giving showing "
        "running "
        "working doing trying looking feeling starting coming using loading wrong empty full blank "
        "spinning killing driving due overdue late no yes ok okay fine"
    ).split()
)
_HAVE_BAD = re.compile(
    r"(?i:(?:any )?(?:idea|clue|time|access|permission|context|answer|problem|"
    r"issue|question|doubt|energy|patience|enough|much|many)\b|"
    r"(?:the|this|that|these|those|my|your|his|her|their|our|its) )"
)
_TASKN = re.compile(
    r"(?i:the|my|this|that|our|your)\s+(?:[\w-]+\s+)?(?:script|query|queries|code|"
    r"file|function|notebook|pipeline|model|tests?|build|server|errors?|output|"
    r"program|app|repo|dataset|table|data|column|sheet|job|command|cell|loop|bug|"
    r"logs?|traceback|stack trace|exception|join|index|kernel|snippet|class|module|"
    r"library|package|problems?|questions?|exercises?|assignments?|homework|editorial|statement|"
    r"solutions?|approach)s?\b"
)
_VAGUE = re.compile(
    r"(?i:a (?:lot|bit|little|few)|lots|something|anything|nothing|stuff|things|"
    r"more|less|so much|much|many)\b"
)
_NEGS = {
    "no longer": "No longer",
    "don't": "Doesn't",
    "dont": "Doesn't",
    "do not": "Does not",
    "never": "Never",
    "can't": "Can't",
    "cant": "Can't",
    "cannot": "Cannot",
    "can not": "Cannot",
    "haven't": "Hasn't",
    "havent": "Hasn't",
    "have not": "Has not",
}
_CAN = (
    r"eat|drink|swim|cook|drive|ride|sleep|stand|tolerate|digest|stomach|handle|focus|"
    r"concentrate|function|live|study|work|stay"
)
# (pattern, page, fact): `x` is the object, cut at a conjunction (`_CUT`); the fact is built
# from the groups (`_fact`)
_TEMPLATES = [
    (re.compile(_LEAD + rf"(?P<q>{p})", re.IGNORECASE), page, fmt)
    for p, page, fmt in (
        (rf"{_IM} (?P<x>\d{{1,2}} years? old)\b", "profile", "Is {x}"),
        (
            rf"{_IM} (?:a bit of|kind of|sort of|somewhat of|more of) (?P<a>an?) (?P<x>.+)",
            "profile",
            "Is {a} {x}",
        ),
        (rf"{_IM} (?P<a>an?) (?P<x>.+)", "profile", "Is {a} {x}"),
        (
            rf"{_IM} "
            rf"(?P<x>(?:1[5-9]|[2-6]\d))(?![\d%.:]|\s*(?:%|min|hour|hr|sec|day|week|month|year|km|"
            r"kg|cm|k\b|percent))\b",
            "profile",
            "~Is {x}",
        ),
        (
            rf"{_IM} (?:(?:kind of|sort of|pretty|quite|really|very|super|fairly|rather|a little|"
            rf"a bit|somewhat|extremely|totally) )?(?P<x>(?:{_TRAIT})\b.*)",
            "profile",
            "Is {x}",
        ),
        (rf"{_IM} (?P<x>the (?:[\w-]+ ){{0,3}}?(?:{_ROLES})\b.*)", "profile", "Is {x}"),
        (rf"{_IM} part of (?P<x>.+)", "profile", "Is part of {x}"),
        (
            rf"{_IM} in (?P<x>(?:my|the) (?:[\w-]+ "
            rf"){{0,2}}?(?:year|semester|sem|row|batch|grade|class|"
            r"team|"
            r"club|society|department|section|branch)\b.*)",
            "profile",
            "Is in {x}",
        ),
        (rf"{_IM} (?P<s>{_SKILL}) (?P<p>at|in|with|to) (?P<x>.+)", "profile", "Is {s} {p} {x}"),
        (
            rf"{_IM} (?P<s>targeting|aiming for|aiming at|preparing for|training for|saving for|"
            r"studying for|pursuing|doing my) (?P<x>.+)",
            "goals",
            "Is {s} {x}",
        ),
        (rf"{_IM} no longer (?P<x>.+)", "profile", "No longer {x}"),
        (rf"{_IM} not (?P<a>an?) (?P<x>.+)", "profile", "Is not {a} {x}"),
        (
            rf"{_IM} not (?P<x>(?:{_DIET}|{_TRAIT})\b.*)",
            "profile",
            "Is not {x}",
        ),  # no article: a list
        (
            rf"(?:now|these days|currently|nowadays) {_IM} in (?P<x>{_PLACE})",
            "profile",
            "~Lives in {x}",
        ),
        (rf"{_IM} (?P<x>{_DIET})\b", "preferences", "Is {x}"),
        (rf"{_IM} allergic to (?P<x>.+)", "profile", "Allergic to {x}"),
        (rf"{_IM} (?P<v>based|located) in (?P<x>.+)", "profile", "{V} in {x}"),
        (rf"{_IM} from (?P<x>.+)", "profile", "From {x}"),
        (rf"i {_ADV}live in (?P<x>.+)", "profile", "Lives in {x}"),
        (rf"i {_ADV}work (?P<p>at|for|as) (?P<x>.+)", "profile", "Works {p} {x}"),
        (
            rf"i lived in (?P<x>{_PLACE}) until (?P<y>(?:[a-z]+ )?\d{{4}})\b",
            "profile",
            "Lived in {x} until {y}",
        ),
        (rf"i {_ADV}study (?P<x>.+)", "profile", "Studies {x}"),
        (rf"i {_ADV}prefer (?P<x>.+)", "preferences", "Prefers {x}"),
        (rf"i {_ADV}use (?P<t>.+?) for (?P<x>.+)", "preferences", "Uses {t} for {x}"),
        # A move or a switch is a line of its own; a place starts with a capital
        (rf"{_IVE} {_ADV}moved to (?P<x>{_PLACE})", "profile", "Moved to {x}"),
        (
            rf"{_IVE} {_ADV}switched from (?P<o>[\w.+#-]+(?: [\w.+#-]+)?) to (?P<x>.+)",
            "preferences",
            "Switched from {o} to {x}",
        ),
        (rf"{_IVE} {_ADV}switched to (?P<x>.+)", "preferences", "Switched to {x}"),
        # one name is kept ("a dog named Bruno"); "cats named Pepper and Salt" keeps none
        (
            rf"i have (?P<a>an?|one|two|three|four|five) (?P<x>(?:(?:{_REL}) )?(?:{_KIN})(?: "
            rf"(?:named|"
            rf"called) (?-i:[A-Z])\w*(?=[.!]*$)| in {_PLACE})?)(?= (?:named|called)\b|[.!]*$)",
            "profile",
            "~Has {a} {x}",
        ),
        (
            r"my (?P<k>name|first name|native language|first language|mother tongue|hometown|"
            r"home town|major|job title) is (?P<x>.+)",
            "profile",
            "{K} is {x}",
        ),
        (r"my (?P<k>favou?rite \w+) is (?P<x>.+)", "preferences", "{K} is {x}"),
        (
            rf"my (?P<k>(?:\w+ )?(?:exam|interview|deadline|viva|defen[cs]e)) is on "
            rf"(?P<x>{_DATE})\b",
            "goals",
            "{K} is on {x}",
        ),
        (
            r"my (?P<mk>(?!favou?rite)[a-z][\w-]*(?: [a-z][\w-]*)?) is (?P<x>.+)",
            "profile",
            "{K} is {x}",
        ),
        (
            rf"i {_ADV}(?P<n>don't|dont|do not|never) (?P<v>{_VERBS}|use) (?P<x>.+)",
            "preferences",
            "{N} {v} {x}",
        ),
        (
            rf"i {_ADV}(?P<n>don't|dont|do not|never|can't|cant|cannot|can not) "
            rf"(?P<v>{_VERBS}|{_CAN})"
            r"(?=[.!]*$)",
            "preferences",
            "{N} {v}",
        ),
        (
            rf"i {_ADV}(?P<n>can't|cant|cannot|can not) (?P<v>{_CAN}) (?P<x>.+)",
            "preferences",
            "{N} {v} {x}",
        ),
        (rf"i {_ADV}(?P<n>no longer) (?P<ov>[a-z]{{2,}}) (?P<x>.+)", "profile", "{N} {v} {x}"),
        (
            rf"i {_ADV}(?P<n>haven't|havent|have not) (?P<v>been|done|taken|travell?ed|visited|"
            r"worked|studied|owned) (?P<x>.+)",
            "profile",
            "{N} {v} {x}",
        ),
        (
            rf"i {_ADV}(?P<n>don't|dont|do not|never) (?P<ov>[a-z]{{2,}}) (?P<x>.+)",
            "preferences",
            "{N} {v} {x}",
        ),
        (rf"i {_ADV}(?P<v>{_VERBS}) (?P<x>.+)", "preferences", "{V} {x}"),
        (
            r"i have (?P<a>an?|\d+|one|two|three|four|five|six|seven|eight|nine|ten) "
            r"(?P<x>(?:[\w-]+ "
            rf"){{0,2}}(?:{_HAVE_NOUN})\b.*)",
            "profile",
            "Has {a} {x}",
        ),
        (
            r"i have (?P<x>(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)\+? years? "
            r"(?:of "
            r")?experience\b.*)",
            "profile",
            "Has {x}",
        ),
        (
            rf"(?:now|these days|currently|nowadays) i {_ADV}use (?P<x>.+)",
            "preferences",
            "Uses {x}",
        ),
        (rf"i {_ADV}(?P<ov>[a-z]{{2,}}) (?P<x>.+)", "preferences", "{V} {x}"),
    )
]
# A standing style order (keep/no/always/never/don't + an answer-style noun), saved to
# me/preferences under STYLE as the owner said it; "this", "the", "it" make it a one-off
STYLE = "Communication"
_NOUN = (
    r"answers|replies|responses|explanations|examples|emojis?|jargon|bullet points|"
    r"markdown|headings|sentences|paragraphs|summaries|comments|type hints"
)
_STYLE_V = (
    r"answer|reply|respond|explain|address|call|speak|talk|start|begin|end|cite|mention|"
    r"format|summari[sz]e|show|give|put|list|structure|stick|use|write|keep|include|add|"
    r"label|present|provide|number|order|sort|translate|spell|comment|name"
)
_PLEASE = r"(?:(?:please|pls|plz|kindly)\s+)?"
_STYLE = re.compile(
    r"(?:(?:and|so|also|btw|ok|okay|oh)\s+)*(?:(?:from now on|going forward|in general)\s+)?"
    rf"{_PLEASE}(?:(?:i (?:want|need|would like|'d like) you to|"
    rf"you (?:should|must|need to|have to)) "
    rf"{_PLEASE})?(?P<x>keep (?:your )?(?:{_NOUN}) (?:short|brief|concise|simple|plain|"
    rf"casual|formal|direct)|no (?:{_NOUN})|(?:always|never|don't|do not) (?:use|add|include|"
    rf"write|give|show|put|start|end|explain)\b.*?\b(?:{_NOUN})\b.*?|"
    rf"(?:always|never) (?:{_STYLE_V})\b.*?)(?:\s+(?:please|pls|plz))?[.!]*",
    re.IGNORECASE,
)
_ONE_OFF = frozenset("this that these those it here above below again one yet now".split())
# a reference to the chat's own answer ("for the second answer") makes an order a one-off
_ONE_TH = re.compile(
    r"\b(?:the )?(?:first|second|third|last|previous|next|above|below|attached|"
    r"following) (?:one|answer|reply|paragraph|section|example|point|part|item|"
    r"query|step|message|line|table|column|row)s?\b",
    re.IGNORECASE,
)
# A clause about someone else ("my friend …", "Ravi says …") is never the owner's
_OTHER = re.compile(
    r"(?:my|our) (?:best )?(?:friend|partner|brother|sister|dad|father|mom|mum|"
    r"mother|parents?|coworker|co-worker|colleague|neighbou?r|boss|manager|wife|"
    r"husband|girlfriend|boyfriend|client|teammate|roommate)s?\b|"
    r"(?-i:[A-Z][a-z]+) (?:says|said|thinks|thought|wants|wanted)\b",
    re.IGNORECASE,
)
# a further statement in the same clause: "I live in Kochi and I'm a student at CUSAT"
_AND = re.compile(
    r"\s+(?:and|but|plus|also|aur|pakshe)\s+(?=(?:now\s+)?(?:i|i'm|im|i've|i'd|my|"
    r"main|"
    r"mera|meri|mere|mujhe|njan|ente|enikku)\b)",
    re.IGNORECASE,
)
# Decision and project phrases, kept for a later pass (`tier0`'s `proposals`), never saved
_DECIDE_MORE = re.compile(
    r"\b(going with|go with|settled on|opted for|let's use|we'll use)\b", re.IGNORECASE
)
_WE = re.compile(r"\b(?:we|we're|we've|we'll|let's|our)\b", re.IGNORECASE)
_PROJECT = re.compile(
    rf"{_LEAD}(?:{_IM}|we're|we are|i've been|we've been) "
    r"(?P<w>building|developing|creating|working on) (?P<x>.+)",
    re.IGNORECASE,
)
_CUT = re.compile(
    r"\s+(?:and|but|so|because|since|though|although|which|who|where|when|"
    r"while|as|until|unless|then|lol|haha)\b.*|\s*[(\[:—–].*",
    re.IGNORECASE | re.DOTALL,
)
_TRAIL = re.compile(
    r"(?:\s+(?:now|currently|these days|nowadays|at present|too|as well|at all))+$", re.IGNORECASE
)
# an object that points at the chat, not at the owner's life ("I like that", "I'm a bit lost")
_DEICTIC = frozenset(
    "i i'm im i've i'd we he she his her their ye yeh woh wo ise isko usko ithu "
    "athu ivide avide ethu yahan wahan vahan theek "
    "thik thaka thaki bahut bohot kuch ready busy "
    "this that these those it its it's your you yours them they here there how "
    "what when where why which who so very really too not bit little lot tad "
    "while few couple total complete huge mess wreck idiot fool".split()
)
MAX_WORDS = 8  # an object's words
PROJECT_WORDS = 12  # a project's name runs longer ("a small Chrome extension for my daily LeetCode
#                    streak"); only ever proposed, never saved
_THAT = re.compile(
    r"\s+that\s.*", re.IGNORECASE | re.DOTALL
)  # a project's "that ..." says what it does
# a reaction to the assistant's own output, not a fact ("I like the second option better"):
# a word pointing at the chat anywhere, "the [word] <chat noun>" (lower case, so "the Design
# Museum" stays), a labelled option ("option B") or a closing comparative
_POINT = frozenset("this that these those it you your yours here above below same".split())
_CHAT_NOUN = (
    r"options?|approach(?:es)?|ideas?|designs?|versions?|ones?|way|answers?|code|"
    r"solutions?|suggestions?|examples?|responses?|explanations?|plans?|layouts?|"
    r"outputs?|results?|fix(?:es)?|changes?|drafts?|wording|structure|format|style|tone|"
    r"first|second|third|last|former|latter|rest|lists?|tables?|diagrams?|charts?|"
    r"fonts?|colou?rs?|ui|UI"
)
_REACTION = re.compile(
    rf"\b(?i:the|both|either|neither)\s+(?:[\w-]+\s+)?(?:{_CHAT_NOUN})\b|"
    r"\b(?i:option|version|draft|choice)\s+(?:[A-Za-z]|\d+)$|"
    r"\b(?i:better|more|most|best|less|instead)$"
)


# One page rule. About the person (identity, body, diet, health limits, handedness,
# languages spoken, where they live) goes to `profile`; likes, dislikes and style go to
# `preferences`. A template's own page is the default; the first row of _ROUTE that fits the fact
# overrides it. ("Doesn't eat meat" is a dislike and stays in preferences; "Can't eat gluten" is
# a limit of the body and goes to profile.)
_ROUTE = [
    (re.compile(rx), page)
    for rx, page in (
        (rf"(?:Is|Is not) (?:{_DIET})\b", "profile"),
        (r"(?:Can't|Cannot|Can not|Has not|Hasn't) ", "profile"),
        (r"(?:Speaks|Doesn't speak|Does not speak) ", "profile"),
        (r"(?:Doesn't|Does not|No longer|Never) lives? in\b", "profile"),
    )
]


# "I used to smoke, I quit two years ago" is one statement over two clauses: "Quit smoking
# two years ago". Matched on the whole sentence, before it is split.
_QUIT = re.compile(
    r"i used to (?P<v>[a-z]{2,})(?: (?P<o>[^,;.!]+?))?\s*[,;]?\s*(?:(?:but|and|then|so) )?(?:i )?"
    r"(?:quit|stopped|gave up)(?: (?:it|that|them))?"
    r"(?: (?P<t>(?:[\w-]+ ){1,2}ago|last (?:year|month|week|summer|winter)|in (?:[a-z]+ )?\d{4}|"
    r"since (?:[a-z]+ )?\d{4}))?[.!]*",
    re.IGNORECASE,
)


# Only explicit markers of a joke or sarcasm skip a sentence; a plain statement stays.
_JOKE = re.compile(
    r"\bsarcas(?:m|tic)\b|\s/s\s*[.!]*$|\bjk\b|\blol[.!]*$|^\s*(?:ha)+,|"
    r"\bsuch a joy\b",
    re.IGNORECASE,
)
