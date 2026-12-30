"""Pydantic types and schemas for Active Learning & Proactive Follow-Up."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

SignalType = Literal[
    "flagged",
    "rating_down",
    "implicit_dissatisfied",
    "rating_up",
    "implicit_positive",
]
SignalPolarity = Literal["negative", "positive"]
SignalStatus = Literal["new", "processed", "dismissed"]

ProposalKind = Literal["fix", "reinforce"]
ProposalTargetType = Literal["kb", "hot_data", "persona", "golden_qa"]
ProposalPriority = Literal["high", "medium", "low"]
ProposalStatus = Literal[
    "pending",
    "approved",
    "applied",
    "rejected",
    "rolled_back",
    "failed",
]


class KbProposalPayload(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    mode: Literal["append_section", "replace_section", "create_doc"] = "append_section"
    source_id: str = Field(alias="sourceId")
    doc_name: str = Field(default="", alias="docName")
    lang: Literal["vi", "en"] = "vi"
    category: str = "general"
    access_policy: str = Field(default="public", alias="accessPolicy")
    section_heading: str = Field(default="", alias="sectionHeading")
    original_snippet: str = Field(default="", alias="originalSnippet")
    proposed_markdown: str = Field(alias="proposedMarkdown")


class HotDataProposalPayload(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    hot_source_id: str = Field(alias="hotSourceId")
    mode: Literal["append", "replace_full"] = "append"
    original_content: str = Field(default="", alias="originalContent")
    proposed_content: str = Field(alias="proposedContent")


class PersonaProposalPayload(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    field: Literal[
        "customInstructions",
        "objectionPlaybook",
        "salesPlaybook",
        "productFactsVi",
        "productFactsEn",
    ]
    mode: Literal["append", "replace"] = "append"
    original_value: str = Field(default="", alias="originalValue")
    proposed_value: str = Field(alias="proposedValue")


class GoldenQaProposalPayload(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    lang: Literal["vi", "en"] = "vi"
    tag: Literal["general", "pricing", "objection", "product", "greeting"] = "general"
    question_text: str = Field(alias="questionText")
    answer_text: str = Field(alias="answerText")
    source_message_id: str | None = Field(default=None, alias="sourceMessageId")


class ProactiveConfig(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    widget_enabled: bool = Field(default=False, alias="widgetEnabled")
    channels_enabled: bool = Field(default=False, alias="channelsEnabled")
    min_assistant_chars: int = Field(default=80, ge=20, le=500, alias="minAssistantChars")
    widget_max_per_session: int = Field(default=2, ge=1, le=5, alias="widgetMaxPerSession")
    channel_max_per_session: int = Field(default=1, ge=1, le=5, alias="channelMaxPerSession")
    widget_idle_seconds: int = Field(default=90, ge=30, le=600, alias="widgetIdleSeconds")
    channel_idle_minutes: int = Field(default=20, ge=5, le=180, alias="channelIdleMinutes")
    channel_max_window_hours: int = Field(default=12, ge=1, le=72, alias="channelMaxWindowHours")
    active_hours_start: str = Field(default="08:00", alias="activeHoursStart")
    active_hours_end: str = Field(default="21:30", alias="activeHoursEnd")
    timezone: str = "Asia/Ho_Chi_Minh"
    generation_mode: Literal["template", "llm"] = Field(default="template", alias="generationMode")
    custom_prompt: str = Field(default="", alias="customPrompt")


class ActiveLearningConfig(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    enabled: bool = True
    daily_run_hour_local: int = Field(default=2, ge=0, le=23, alias="dailyRunHourLocal")
    timezone: str = "Asia/Ho_Chi_Minh"
    max_conversations_per_run: int = Field(default=40, ge=1, le=200, alias="maxConversationsPerRun")
    max_signals_per_run: int = Field(default=60, ge=1, le=300, alias="maxSignalsPerRun")
    implicit_signals_enabled: bool = Field(default=True, alias="implicitSignalsEnabled")
    email_digest_enabled: bool = Field(default=True, alias="emailDigestEnabled")
    proactive: ProactiveConfig = Field(default_factory=ProactiveConfig)

    def to_api_dict(self) -> dict[str, Any]:
        return self.model_dump(by_alias=True)


class ImplicitSignalDetection(BaseModel):
    model_config = ConfigDict(frozen=True)

    signal_type: Literal["implicit_dissatisfied", "implicit_positive"]
    polarity: SignalPolarity
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str


class LearningSignal(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    session_id: str = Field(alias="sessionId")
    message_id: str | None = Field(default=None, alias="messageId")
    trigger_message_id: str | None = Field(default=None, alias="triggerMessageId")
    lang: str = "vi"
    channel: str = "website"
    signal_type: SignalType = Field(alias="signalType")
    polarity: SignalPolarity
    priority: int = 1
    confidence: float = 1.0
    reason: str | None = None
    user_question: str | None = Field(default=None, alias="userQuestion")
    assistant_answer: str | None = Field(default=None, alias="assistantAnswer")
    followup_text: str | None = Field(default=None, alias="followupText")
    decision_json: str | None = Field(default=None, alias="decisionJson")
    status: SignalStatus = "new"
    judge_reason: str | None = Field(default=None, alias="judgeReason")
    proposal_id: str | None = Field(default=None, alias="proposalId")
    created_at: str = Field(alias="createdAt")
    processed_at: str | None = Field(default=None, alias="processedAt")


class LearningProposal(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    run_id: str | None = Field(default=None, alias="runId")
    kind: ProposalKind
    target_type: ProposalTargetType = Field(alias="targetType")
    target_id: str = Field(default="", alias="targetId")
    topic_key: str = Field(default="", alias="topicKey")
    title: str
    diagnosis: str
    root_cause: str | None = Field(default=None, alias="rootCause")
    confidence: float = 0.7
    priority: ProposalPriority = "medium"
    signal_count: int = Field(default=1, alias="signalCount")
    evidence_json: str = Field(default="[]", alias="evidenceJson")
    proposed_payload_json: str = Field(alias="proposedPayloadJson")
    admin_edited_payload_json: str | None = Field(default=None, alias="adminEditedPayloadJson")
    rollback_snapshot_json: str | None = Field(default=None, alias="rollbackSnapshotJson")
    applied_result_json: str | None = Field(default=None, alias="appliedResultJson")
    status: ProposalStatus = "pending"
    reviewed_by: str | None = Field(default=None, alias="reviewedBy")
    review_note: str | None = Field(default=None, alias="reviewNote")
    created_at: str = Field(alias="createdAt")
    updated_at: str = Field(alias="updatedAt")
    reviewed_at: str | None = Field(default=None, alias="reviewedAt")


class LearningRun(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    trigger_source: Literal["cron", "manual"] = Field(alias="triggerSource")
    status: Literal["running", "completed", "failed"]
    signals_scanned: int = Field(default=0, alias="signalsScanned")
    signals_confirmed: int = Field(default=0, alias="signalsConfirmed")
    signals_dismissed: int = Field(default=0, alias="signalsDismissed")
    proposals_created: int = Field(default=0, alias="proposalsCreated")
    proposals_merged: int = Field(default=0, alias="proposalsMerged")
    error_message: str | None = Field(default=None, alias="errorMessage")
    started_at: str = Field(alias="startedAt")
    finished_at: str | None = Field(default=None, alias="finishedAt")
