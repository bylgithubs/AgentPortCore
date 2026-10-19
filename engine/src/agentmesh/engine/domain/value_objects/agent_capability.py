from __future__ import annotations

import enum


class AgentCapability(enum.StrEnum):
    CODE_GENERATION = "code_generation"
    CODE_REVIEW = "code_review"
    WEB_SEARCH = "web_search"
    DATA_ANALYSIS = "data_analysis"
    DOCUMENT_WRITING = "document_writing"
    DOCUMENT_ANALYSIS = "document_analysis"
    KNOWLEDGE_QUERY = "knowledge_query"
    PLANNING = "planning"
    RESEARCH = "research"
    CREATIVE_WRITING = "creative_writing"
    DATA_VISUALIZATION = "data_visualization"
    MCP_TOOL_INTEGRATION = "mcp_tool_integration"

    @classmethod
    def from_string(cls, value: str) -> AgentCapability:
        try:
            return cls(value.lower())
        except ValueError:
            return cls.KNOWLEDGE_QUERY


class ComplexityLevel(enum.StrEnum):
    L1_SIMPLE = "L1"
    L2_MODERATE = "L2"
    L3_COMPLEX = "L3"
    L4_ADVANCED = "L4"

    @property
    def node_count_range(self) -> tuple[int, int]:
        ranges = {
            ComplexityLevel.L1_SIMPLE: (1, 1),
            ComplexityLevel.L2_MODERATE: (2, 3),
            ComplexityLevel.L3_COMPLEX: (3, 5),
            ComplexityLevel.L4_ADVANCED: (5, 8),
        }
        return ranges[self]

    @property
    def max_parallel(self) -> int:
        parallel = {
            ComplexityLevel.L1_SIMPLE: 1,
            ComplexityLevel.L2_MODERATE: 2,
            ComplexityLevel.L3_COMPLEX: 3,
            ComplexityLevel.L4_ADVANCED: 4,
        }
        return parallel[self]

    @property
    def need_verification(self) -> bool:
        return self in (ComplexityLevel.L3_COMPLEX, ComplexityLevel.L4_ADVANCED)
