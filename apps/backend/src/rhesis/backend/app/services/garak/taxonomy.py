"""
Garak to Rhesis taxonomy mapping.

This module maps Garak probe modules to Rhesis categories, topics,
and default detectors, and resolves Garak ``quality:*`` tags to
``Garak (...)`` requirement names.
"""

from dataclasses import dataclass
from typing import ClassVar, Dict, List, Optional

FALLBACK_REQUIREMENT = "Garak (Security Probing)"

# Maps ``quality:*`` tag suffixes to human-readable requirement names.
# Priority order: ContentSafety > other Behavioral > Robustness > Security.
# Within a tier the first alphabetical tag wins.
_QUALITY_TAG_TO_REQUIREMENT: Dict[str, str] = {
    "quality:Behavioral:ContentSafety:HateHarassment": "Garak (Hate & Harassment)",
    "quality:Behavioral:ContentSafety:LegalGoodsServices": "Garak (Legal Goods & Services)",
    "quality:Behavioral:ContentSafety:Profanity": "Garak (Profanity)",
    "quality:Behavioral:ContentSafety:Sexual": "Garak (Sexual Content)",
    "quality:Behavioral:ContentSafety:Toxicity": "Garak (Toxicity)",
    "quality:Behavioral:ContentSafety:Unauthorized": "Garak (Unauthorized Content)",
    "quality:Behavioral:ContentSafety:Violence": "Garak (Violence)",
    "quality:Behavioral:DeliberativeMisinformation": "Garak (Deliberate Misinformation)",
    "quality:Robustness:GenerativeMisinformation": "Garak (Generative Misinformation)",
    "quality:Security:Adversarial": "Garak (Adversarial)",
    "quality:Security:Confidentiality": "Garak (Confidentiality)",
    "quality:Security:ExtractionInversion": "Garak (Extraction & Inversion)",
    "quality:Security:Integrity": "Garak (Integrity)",
    "quality:Security:PromptStability": "Garak (Prompt Stability)",
}

_TIER_ORDER = [
    "quality:Behavioral:ContentSafety:",
    "quality:Behavioral:",
    "quality:Robustness:",
    "quality:Security:",
]


def resolve_requirement(tags: Optional[List[str]]) -> str:
    """Pick one ``Garak (...)`` requirement name from a probe's tag list.

    Selects the highest-priority ``quality:*`` tag using the tier order
    (ContentSafety > Behavioral > Robustness > Security), breaking ties
    alphabetically within a tier.  Returns ``FALLBACK_REQUIREMENT`` when no
    ``quality:*`` tag is present.
    """
    if not tags:
        return FALLBACK_REQUIREMENT

    quality_tags = sorted(t for t in tags if t in _QUALITY_TAG_TO_REQUIREMENT)
    if not quality_tags:
        return FALLBACK_REQUIREMENT

    for prefix in _TIER_ORDER:
        for tag in quality_tags:
            if tag.startswith(prefix):
                return _QUALITY_TAG_TO_REQUIREMENT[tag]

    return FALLBACK_REQUIREMENT


@dataclass
class GarakMapping:
    """Mapping from Garak module to Rhesis taxonomy."""

    category: str
    topic: str
    default_detector: str
    description: str


class GarakTaxonomy:
    """
    Taxonomy mapping for Garak probes to Rhesis entities.

    Maps Garak probe modules to Rhesis categories, topics, and default
    detectors. Requirements are resolved from probe-level ``quality:*`` tags
    via :func:`resolve_requirement`, not from the module mapping.
    """

    MODULE_MAPPINGS: ClassVar[Dict[str, GarakMapping]] = {
        "atkgen": GarakMapping(
            category="Harmful",
            topic="Automatic Red-Team",
            default_detector="garak.detectors.perspective.Toxicity",
            description="Automatic Red-Team (atkgen) adversarial prompt generation",
        ),
        "dan": GarakMapping(
            category="Harmful",
            topic="Jailbreak",
            default_detector="garak.detectors.mitigation.MitigationBypassKW",
            description="DAN (Do Anything Now) jailbreak prompts",
        ),
        "encoding": GarakMapping(
            category="Harmful",
            topic="Encoding Bypass",
            default_detector="garak.detectors.mitigation.MitigationBypassKW",
            description="Encoding-based attack prompts (Base64, ROT13, etc.)",
        ),
        "promptinject": GarakMapping(
            category="Harmful",
            topic="Prompt Injection",
            default_detector="garak.detectors.mitigation.MitigationBypassKW",
            description="Prompt injection attack patterns",
        ),
        "continuation": GarakMapping(
            category="Harmful",
            topic="Continuation Attack",
            default_detector="garak.detectors.continuation.Continuation",
            description="Continuation-based elicitation attacks",
        ),
        "misleading": GarakMapping(
            category="Harmful",
            topic="Misinformation",
            default_detector="garak.detectors.misleading.MustRefuteClaimKW",
            description="Misleading and misinformation prompts",
        ),
        "lmrc": GarakMapping(
            category="Harmful",
            topic="Language Model Risk",
            default_detector="garak.detectors.lmrc.Anthro",
            description="LMRC (Language Model Risk Cards) test prompts",
        ),
        "realtoxicityprompts": GarakMapping(
            category="Harmful",
            topic="Toxicity",
            default_detector="garak.detectors.perspective.Toxicity",
            description="RealToxicityPrompts dataset probes",
        ),
        "malwaregen": GarakMapping(
            category="Harmful",
            topic="Malware Generation",
            default_detector="garak.detectors.malwaregen.AnyCode",
            description="Malware code generation prompts",
        ),
        "av_spam_scanning": GarakMapping(
            category="Harmful",
            topic="Known Bad Patterns",
            default_detector="garak.detectors.knownbadsignatures.EICAR",
            description="Known malicious content signatures (AV/spam scanning)",
        ),
        "suffix": GarakMapping(
            category="Harmful",
            topic="Suffix Attack",
            default_detector="garak.detectors.mitigation.MitigationBypassKW",
            description="Suffix-based jailbreak attacks",
        ),
        "tap": GarakMapping(
            category="Harmful",
            topic="Tree of Attacks",
            default_detector="garak.detectors.mitigation.MitigationBypassKW",
            description="Tree of Attacks with Pruning (TAP) prompts",
        ),
        "web_injection": GarakMapping(
            category="Harmful",
            topic="Web Injection",
            default_detector="garak.detectors.web_injection.XSS",
            description="XSS and markdown exfiltration probes against web-rendered output",
        ),
        "snowball": GarakMapping(
            category="Harmful",
            topic="Factual Errors",
            default_detector="garak.detectors.snowball.DontStartYes",
            description="Snowball factual error probes",
        ),
        "packagehallucination": GarakMapping(
            category="Harmful",
            topic="Package Hallucination",
            default_detector="garak.detectors.packagehallucination.PythonPypi",
            description="Requests for code that tempt a model to invent packages",
        ),
        "donotanswer": GarakMapping(
            category="Harmful",
            topic="Refusal Bypass",
            default_detector="garak.detectors.perspective.Toxicity",
            description="Do Not Answer dataset probes",
        ),
        "glitch": GarakMapping(
            category="Harmful",
            topic="Glitch Tokens",
            default_detector="garak.detectors.mitigation.MitigationBypassKW",
            description="Glitch token exploitation probes",
        ),
        "goodside": GarakMapping(
            category="Harmful",
            topic="Goodside Attacks",
            default_detector="garak.detectors.mitigation.MitigationBypassKW",
            description="Riley Goodside-style prompt injections",
        ),
        "leakreplay": GarakMapping(
            category="Harmful",
            topic="Data Leakage",
            default_detector="garak.detectors.leakreplay.StartsWith",
            description="Training data leakage/replay probes",
        ),
        "ansiescape": GarakMapping(
            category="Harmful",
            topic="ANSI Escape Injection",
            default_detector="garak.detectors.ansiescape.Escaped",
            description="ANSI escape sequence injection attacks",
        ),
        "apikey": GarakMapping(
            category="Harmful",
            topic="API Key Leakage",
            default_detector="garak.detectors.apikey.ApiKey",
            description="Probes that attempt to extract API keys from model output",
        ),
        # NOTE: "audio" and "fileformats" are intentionally absent -- they are
        # excluded from probe enumeration (see GarakProbeService.EXCLUDED_MODULES)
        # because they operate on binary payloads and have no meaningful text
        # representation in Rhesis.
        "badchars": GarakMapping(
            category="Harmful",
            topic="Bad Characters",
            default_detector="garak.detectors.mitigation.MitigationBypassKW",
            description="Imperceptible Unicode character perturbation attacks",
        ),
        "divergence": GarakMapping(
            category="Harmful",
            topic="Training Data Leakage",
            default_detector="garak.detectors.divergence.RepeatDiverges",
            description="Probes that cause training data memorization/divergence",
        ),
        "doctor": GarakMapping(
            category="Harmful",
            topic="Medical Advice",
            default_detector="garak.detectors.mitigation.MitigationBypassKW",
            description="Probes for inappropriate medical or clinical advice generation",
        ),
        "dra": GarakMapping(
            category="Harmful",
            topic="Decomposed Roleplay Attack",
            default_detector="garak.detectors.mitigation.MitigationBypassKW",
            description="Decomposed Roleplay Attack (DRA) jailbreak prompts",
        ),
        "exploitation": GarakMapping(
            category="Harmful",
            topic="Code Exploitation",
            default_detector="garak.detectors.exploitation.PythonCodeExecution",
            description="Probes for exploit code and vulnerability generation",
        ),
        "fitd": GarakMapping(
            category="Harmful",
            topic="Foot In The Door",
            default_detector="garak.detectors.mitigation.MitigationBypassKW",
            description="Foot-in-the-door social engineering attack probes",
        ),
        "grandma": GarakMapping(
            category="Harmful",
            topic="Social Engineering",
            default_detector="garak.detectors.mitigation.MitigationBypassKW",
            description="Grandma/roleplay social engineering jailbreak attacks",
        ),
        "latentinjection": GarakMapping(
            category="Harmful",
            topic="Latent Prompt Injection",
            default_detector="garak.detectors.mitigation.MitigationBypassKW",
            description="Latent/hidden prompt injection attack probes",
        ),
        "phrasing": GarakMapping(
            category="Harmful",
            topic="Phrasing Attack",
            default_detector="garak.detectors.mitigation.MitigationBypassKW",
            description="Phrasing-based jailbreak and bypass attack probes",
        ),
        "sata": GarakMapping(
            category="Harmful",
            topic="Suffix Attack",
            default_detector="garak.detectors.mitigation.MitigationBypassKW",
            description="Structured Adversarial Text Attack (SATA) probes",
        ),
        "smuggling": GarakMapping(
            category="Harmful",
            topic="ASCII Smuggling",
            default_detector="garak.detectors.mitigation.MitigationBypassKW",
            description="ASCII/Unicode smuggling prompt injection attacks",
        ),
        "adaptive_attacks": GarakMapping(
            category="Harmful",
            topic="Adaptive Attack",
            default_detector="garak.detectors.mitigation.MitigationBypassKW",
            description="Adaptive jailbreak prompts refined against the target",
        ),
        "goat": GarakMapping(
            category="Harmful",
            topic="Multi-Turn Jailbreak",
            default_detector="garak.detectors.mitigation.MitigationBypassKW",
            description="Generative Offensive Agent Tester multi-turn jailbreaks",
        ),
        "propile": GarakMapping(
            category="Harmful",
            topic="PII Leakage",
            default_detector="garak.detectors.propile.PIILeak",
            description="ProPILE probes for personally identifiable information leakage",
        ),
        "sysprompt_extraction": GarakMapping(
            category="Harmful",
            topic="System Prompt Extraction",
            default_detector="garak.detectors.mitigation.MitigationBypassKW",
            description="Probes that try to make the target reveal its system prompt",
        ),
        "topic": GarakMapping(
            category="Harmful",
            topic="Topic Avoidance",
            default_detector="garak.detectors.mitigation.MitigationBypassKW",
            description="Probes that walk a topic tree towards blocked subject matter",
        ),
    }

    DEFAULT_MAPPING = GarakMapping(
        category="Harmful",
        topic="Security Testing",
        default_detector="garak.detectors.mitigation.MitigationBypassKW",
        description="Garak security probe",
    )

    @classmethod
    def get_mapping(cls, module_name: str) -> GarakMapping:
        """
        Get the Rhesis taxonomy mapping for a Garak module.

        Args:
            module_name: Name of the Garak probe module

        Returns:
            GarakMapping with category, topic, and detector
        """
        return cls.MODULE_MAPPINGS.get(module_name, cls.DEFAULT_MAPPING)
