"""Engine and map detection from the files the user supplies."""

from codport.detect.detector import DetectionResult, Detector, EngineCandidate, detect
from codport.detect.signatures import (
    EXPORT_ONLY,
    OAT_SUPPORTED,
    SIGNATURES,
    Signature,
    engine_is_supported,
    identify_fastfile,
)

__all__ = [
    "EXPORT_ONLY",
    "OAT_SUPPORTED",
    "SIGNATURES",
    "DetectionResult",
    "Detector",
    "EngineCandidate",
    "Signature",
    "detect",
    "engine_is_supported",
    "identify_fastfile",
]
