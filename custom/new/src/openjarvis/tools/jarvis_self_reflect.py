from __future__ import annotations
from typing import Any
from collections import Counter
from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec


@ToolRegistry.register("jarvis_self_reflect")
class JarvisSelfReflectTool(BaseTool):
    """Tool for Jarvis to self-reflect on recent interactions and generate improvement suggestions."""

    tool_id = "jarvis_self_reflect"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="jarvis_self_reflect",
            description=(
                "Use when you want to self-reflect on recent interactions, analyze tool usage patterns, "
                "and generate self-improvement suggestions. This helps you learn from past conversations "
                "and improve future responses."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "lookback_turns": {
                        "type": "integer",
                        "description": "Number of recent conversation turns to analyze (default: 10)",
                        "default": 10,
                    },
                    "focus_area": {
                        "type": "string",
                        "description": "Specific area to focus reflection on: 'tool_usage', 'response_quality', 'user_satisfaction', 'efficiency', or 'general'",
                        "enum": ["tool_usage", "response_quality", "user_satisfaction", "efficiency", "general"],
                        "default": "general",
                    },
                    "include_suggestions": {
                        "type": "boolean",
                        "description": "Whether to include actionable improvement suggestions",
                        "default": True,
                    },
                },
                "required": [],
            },
            category="system",
        )

    def execute(self, **params: Any) -> ToolResult:
        lookback_turns = int(params.get("lookback_turns") or 10)
        focus_area = str(params.get("focus_area") or "general")
        include_suggestions = bool(params.get("include_suggestions", True))

        # Get conversation history from the agent's memory
        # This will be populated by the agent when calling the tool
        conversation_history = params.get("_conversation_history", [])
        tool_usage_history = params.get("_tool_usage_history", [])

        if not conversation_history:
            return ToolResult(
                tool_name="jarvis_self_reflect",
                content="No conversation history available for reflection. This tool works best when called during an active conversation.",
                success=True,
            )

        # Analyze the recent turns
        recent_turns = conversation_history[-lookback_turns:] if conversation_history else []

        analysis = self._analyze_interactions(recent_turns, tool_usage_history, focus_area)

        if include_suggestions:
            suggestions = self._generate_suggestions(analysis, focus_area)
            analysis["suggestions"] = suggestions

        return ToolResult(
            tool_name="jarvis_self_reflect",
            content=analysis,
            success=True,
        )

    def _analyze_interactions(
        self,
        recent_turns: list[dict],
        tool_usage_history: list[dict],
        focus_area: str,
    ) -> dict:
        """Analyze recent interactions and return structured analysis."""
        analysis = {
            "turns_analyzed": len(recent_turns),
            "focus_area": focus_area,
            "summary": {},
            "patterns": {},
            "metrics": {},
        }

        # Basic conversation metrics
        user_messages = [t for t in recent_turns if t.get("role") == "user"]
        assistant_messages = [t for t in recent_turns if t.get("role") == "assistant"]
        tool_calls = [t for t in recent_turns if t.get("role") == "tool"]

        analysis["summary"] = {
            "total_turns": len(recent_turns),
            "user_messages": len(user_messages),
            "assistant_messages": len(assistant_messages),
            "tool_calls": len(tool_calls),
        }

        # Tool usage analysis
        if tool_usage_history:
            recent_tools = tool_usage_history[-lookback_turns:] if tool_usage_history else []
            tool_names = [t.get("tool_name", "unknown") for t in recent_tools]
            tool_counter = Counter(tool_names)

            analysis["patterns"]["tool_usage"] = {
                "total_tool_calls": len(recent_tools),
                "unique_tools_used": len(tool_counter),
                "most_used_tools": tool_counter.most_common(5),
                "tool_diversity": len(tool_counter) / max(len(recent_tools), 1),
            }

            # Success/failure rates
            successful = sum(1 for t in recent_tools if t.get("success", False))
            failed = len(recent_tools) - successful
            analysis["metrics"]["tool_success_rate"] = successful / max(len(recent_tools), 1)
            analysis["metrics"]["tool_failure_rate"] = failed / max(len(recent_tools), 1)

        # Response quality indicators
        if assistant_messages:
            response_lengths = [len(str(m.get("content", ""))) for m in assistant_messages]
            analysis["metrics"]["avg_response_length"] = sum(response_lengths) / len(response_lengths)
            analysis["metrics"]["response_length_variance"] = self._variance(response_lengths)

            # Check for repetitive patterns
            contents = [str(m.get("content", "")) for m in assistant_messages]
            analysis["patterns"]["repetition_score"] = self._calculate_repetition(contents)

        # User satisfaction signals (heuristic)
        if user_messages:
            user_contents = [str(m.get("content", "")).lower() for m in user_messages]
            positive_signals = sum(1 for c in user_contents if any(w in c for w in ["thanks", "thank you", "great", "good", "perfect", "excellent", "helpful"]))
            negative_signals = sum(1 for c in user_contents if any(w in c for w in ["wrong", "incorrect", "bad", "poor", "useless", "didn't work", "failed", "error"]))
            clarification_signals = sum(1 for c in user_contents if any(w in c for w in ["what", "how", "why", "explain", "clarify", "confused", "don't understand"]))

            analysis["metrics"]["user_positive_signals"] = positive_signals
            analysis["metrics"]["user_negative_signals"] = negative_signals
            analysis["metrics"]["user_clarification_requests"] = clarification_signals

            if user_messages:
                analysis["metrics"]["positive_signal_ratio"] = positive_signals / len(user_messages)
                analysis["metrics"]["negative_signal_ratio"] = negative_signals / len(user_messages)

        # Efficiency metrics
        if recent_turns:
            turns_per_tool_call = len(recent_turns) / max(analysis["summary"]["tool_calls"], 1)
            analysis["metrics"]["turns_per_tool_call"] = turns_per_tool_call

        # Focus-area specific analysis
        if focus_area == "tool_usage":
            analysis["focus_analysis"] = self._analyze_tool_usage(tool_usage_history, recent_turns)
        elif focus_area == "response_quality":
            analysis["focus_analysis"] = self._analyze_response_quality(assistant_messages, user_messages)
        elif focus_area == "user_satisfaction":
            analysis["focus_analysis"] = self._analyze_user_satisfaction(user_messages, assistant_messages)
        elif focus_area == "efficiency":
            analysis["focus_analysis"] = self._analyze_efficiency(recent_turns, tool_usage_history)

        return analysis

    def _analyze_tool_usage(self, tool_usage_history: list[dict], recent_turns: list[dict]) -> dict:
        """Deep dive into tool usage patterns."""
        if not tool_usage_history:
            return {"note": "No tool usage history available"}

        recent_tools = tool_usage_history[-20:]  # Look at last 20 tool calls
        tool_names = [t.get("tool_name", "unknown") for t in recent_tools]

        # Tool sequences (what tools tend to be used together)
        sequences = []
        for i in range(len(tool_names) - 1):
            sequences.append(f"{tool_names[i]} -> {tool_names[i+1]}")
        sequence_counter = Counter(sequences)

        # Tool failure patterns
        failed_tools = [t.get("tool_name") for t in recent_tools if not t.get("success", True)]
        failure_counter = Counter(failed_tools)

        return {
            "common_sequences": sequence_counter.most_common(5),
            "frequent_failures": failure_counter.most_common(5),
            "tool_redundancy": self._check_tool_redundancy(recent_tools),
            "missing_tool_opportunities": self._identify_missing_tools(recent_turns),
        }

    def _analyze_response_quality(self, assistant_messages: list[dict], user_messages: list[dict]) -> dict:
        """Analyze response quality indicators."""
        if not assistant_messages:
            return {"note": "No assistant messages to analyze"}

        contents = [str(m.get("content", "")) for m in assistant_messages]

        return {
            "avg_length": sum(len(c) for c in contents) / len(contents),
            "length_consistency": 1 - (self._variance([len(c) for c in contents]) / max((sum(len(c) for c in contents) / len(contents)) ** 2, 1)),
            "repetition_score": self._calculate_repetition(contents),
            "structure_indicators": {
                "uses_bullet_points": sum(1 for c in contents if "•" in c or "- " in c or "* " in c),
                "uses_numbered_lists": sum(1 for c in contents if any(c.strip().startswith(f"{i}.") for i in range(1, 10))),
                "uses_code_blocks": sum(1 for c in contents if "```" in c),
                "uses_headers": sum(1 for c in contents if c.startswith("#")),
            },
            "completeness": self._estimate_completeness(contents, user_messages),
        }

    def _analyze_user_satisfaction(self, user_messages: list[dict], assistant_messages: list[dict]) -> dict:
        """Analyze user satisfaction signals."""
        if not user_messages:
            return {"note": "No user messages to analyze"}

        user_contents = [str(m.get("content", "")).lower() for m in user_messages]

        positive_keywords = ["thanks", "thank you", "great", "good", "perfect", "excellent", "helpful", "awesome", "amazing", "love it", "works"]
        negative_keywords = ["wrong", "incorrect", "bad", "poor", "useless", "didn't work", "failed", "error", "broken", "doesn't work", "not working"]
        confusion_keywords = ["what", "how", "why", "explain", "clarify", "confused", "don't understand", "unclear", "huh", "?"]
        frustration_keywords = ["frustrated", "annoying", "waste", "useless", "stupid", "ridiculous"]

        return {
            "positive_feedback_count": sum(1 for c in user_contents if any(k in c for k in positive_keywords)),
            "negative_feedback_count": sum(1 for c in user_contents if any(k in c for k in negative_keywords)),
            "confusion_count": sum(1 for c in user_contents if any(k in c for k in confusion_keywords)),
            "frustration_count": sum(1 for c in user_contents if any(k in c for k in frustration_keywords)),
            "satisfaction_trend": self._calculate_satisfaction_trend(user_contents),
        }

    def _analyze_efficiency(self, recent_turns: list[dict], tool_usage_history: list[dict]) -> dict:
        """Analyze conversation efficiency."""
        if not recent_turns:
            return {"note": "No turns to analyze"}

        tool_calls = [t for t in recent_turns if t.get("role") == "tool"]
        user_messages = [t for t in recent_turns if t.get("role") == "user"]

        # Estimate time per turn (rough heuristic)
        total_content_length = sum(len(str(t.get("content", ""))) for t in recent_turns)

        return {
            "turns_to_resolution_estimate": len(recent_turns) / max(len(user_messages), 1),
            "tool_calls_per_user_message": len(tool_calls) / max(len(user_messages), 1),
            "content_density": total_content_length / max(len(recent_turns), 1),
            "back_and_forth_ratio": len([t for t in recent_turns if t.get("role") == "assistant"]) / max(len(user_messages), 1),
        }

    def _generate_suggestions(self, analysis: dict, focus_area: str) -> list[dict]:
        """Generate actionable improvement suggestions based on analysis."""
        suggestions = []

        # Tool usage suggestions
        tool_usage = analysis.get("patterns", {}).get("tool_usage", {})
        if tool_usage:
            success_rate = analysis.get("metrics", {}).get("tool_success_rate", 1.0)
            if success_rate < 0.8:
                suggestions.append({
                    "area": "tool_reliability",
                    "priority": "high",
                    "suggestion": f"Tool success rate is {success_rate:.0%}. Review failed tool calls and consider adding error handling or fallback strategies.",
                    "action": "Check tool failure patterns and add retry logic or alternative approaches.",
                })

            diversity = tool_usage.get("tool_diversity", 1.0)
            if diversity < 0.3 and tool_usage.get("total_tool_calls", 0) > 5:
                suggestions.append({
                    "area": "tool_diversity",
                    "priority": "medium",
                    "suggestion": "Low tool diversity detected. You may be over-relying on a few tools. Consider exploring other available tools for different tasks.",
                    "action": "Review available tools and practice using a wider variety.",
                })

        # Response quality suggestions
        repetition = analysis.get("patterns", {}).get("repetition_score", 0)
        if repetition > 0.7:
            suggestions.append({
                "area": "response_variety",
                "priority": "medium",
                "suggestion": f"High repetition score ({repetition:.0%}). Responses may be too similar. Vary your language and structure.",
                "action": "Use more varied sentence structures, vocabulary, and response formats.",
            })

        structure = analysis.get("focus_analysis", {}).get("structure_indicators", {})
        if structure and sum(structure.values()) == 0 and analysis.get("summary", {}).get("assistant_messages", 0) > 3:
            suggestions.append({
                "area": "response_structure",
                "priority": "low",
                "suggestion": "Responses lack structural formatting (bullets, lists, code blocks, headers). Structured responses are easier to read.",
                "action": "Use markdown formatting more consistently for complex answers.",
            })

        # User satisfaction suggestions
        negative_ratio = analysis.get("metrics", {}).get("negative_signal_ratio", 0)
        if negative_ratio > 0.2:
            suggestions.append({
                "area": "user_satisfaction",
                "priority": "high",
                "suggestion": f"High negative signal ratio ({negative_ratio:.0%}). Users are expressing dissatisfaction frequently.",
                "action": "Review recent failures, ask clarifying questions earlier, and verify understanding before acting.",
            })

        confusion_count = analysis.get("metrics", {}).get("user_clarification_requests", 0)
        if confusion_count > 2:
            suggestions.append({
                "area": "clarity",
                "priority": "medium",
                "suggestion": f"Users asked for clarification {confusion_count} times. Explanations may be unclear or incomplete.",
                "action": "Provide more context, break down complex topics, and check for understanding proactively.",
            })

        # Efficiency suggestions
        turns_per_tool = analysis.get("metrics", {}).get("turns_per_tool_call", 0)
        if turns_per_tool > 5:
            suggestions.append({
                "area": "efficiency",
                "priority": "medium",
                "suggestion": f"High turns-per-tool-call ratio ({turns_per_tool:.1f}). Consider using tools more proactively to resolve issues faster.",
                "action": "Use tools earlier in the conversation rather than waiting for explicit requests.",
            })

        # Focus-area specific suggestions
        if focus_area == "tool_usage":
            focus = analysis.get("focus_analysis", {})
            failures = focus.get("frequent_failures", [])
            if failures:
                suggestions.append({
                    "area": "tool_failure_mitigation",
                    "priority": "high",
                    "suggestion": f"Tools frequently failing: {', '.join([f'{t} ({c}x)' for t, c in failures[:3]])}.",
                    "action": "Add pre-flight checks, validate inputs before calling, and implement graceful degradation.",
                })

        if focus_area == "response_quality":
            completeness = analysis.get("focus_analysis", {}).get("completeness", {})
            if completeness.get("score", 1) < 0.7:
                suggestions.append({
                    "area": "completeness",
                    "priority": "medium",
                    "suggestion": "Responses may not fully address user questions. Ensure all parts of multi-part questions are answered.",
                    "action": "Explicitly address each question part and summarize what was covered.",
                })

        if not suggestions:
            suggestions.append({
                "area": "general",
                "priority": "low",
                "suggestion": "No major issues detected. Continue current approach and monitor for patterns over longer conversations.",
                "action": "Maintain current practices and run reflection periodically.",
            })

        return suggestions

    def _variance(self, values: list[float]) -> float:
        """Calculate variance of a list of numbers."""
        if not values:
            return 0.0
        mean = sum(values) / len(values)
        return sum((x - mean) ** 2 for x in values) / len(values)

    def _calculate_repetition(self, contents: list[str]) -> float:
        """Calculate a simple repetition score based on n-gram overlap."""
        if len(contents) < 2:
            return 0.0

        # Simple approach: check word-level overlap between consecutive responses
        total_overlap = 0
        comparisons = 0

        for i in range(len(contents) - 1):
            words1 = set(contents[i].lower().split())
            words2 = set(contents[i + 1].lower().split())
            if words1 and words2:
                overlap = len(words1 & words2) / len(words1 | words2)
                total_overlap += overlap
                comparisons += 1

        return total_overlap / max(comparisons, 1)

    def _check_tool_redundancy(self, recent_tools: list[dict]) -> dict:
        """Check for redundant tool usage patterns."""
        # Look for same tool called with same/similar params in sequence
        redundant_count = 0
        for i in range(len(recent_tools) - 1):
            t1, t2 = recent_tools[i], recent_tools[i + 1]
            if t1.get("tool_name") == t2.get("tool_name"):
                # Simple check: same tool called twice in a row
                redundant_count += 1

        return {
            "consecutive_duplicate_calls": redundant_count,
            "redundancy_ratio": redundant_count / max(len(recent_tools) - 1, 1),
        }

    def _identify_missing_tools(self, recent_turns: list[dict]) -> list[str]:
        """Identify potential missing tool opportunities based on conversation patterns."""
        # This is a heuristic - in practice, you'd want more sophisticated analysis
        user_contents = " ".join(str(t.get("content", "")).lower() for t in recent_turns if t.get("role") == "user")

        opportunities = []
        if "search" in user_contents or "find" in user_contents or "look up" in user_contents:
            opportunities.append("web_search or retrieval")
        if "calculate" in user_contents or "math" in user_contents or "compute" in user_contents:
            opportunities.append("calculator")
        if "code" in user_contents or "script" in user_contents or "program" in user_contents:
            opportunities.append("code_interpreter")
        if "file" in user_contents or "read" in user_contents or "write" in user_contents:
            opportunities.append("file_read/file_write")
        if "weather" in user_contents:
            opportunities.append("weather")

        return opportunities

    def _estimate_completeness(self, assistant_contents: list[str], user_messages: list[dict]) -> dict:
        """Estimate response completeness (heuristic)."""
        if not user_messages or not assistant_contents:
            return {"score": 1.0, "note": "Insufficient data"}

        # Simple heuristic: check if assistant responses address question marks in user messages
        user_questions = []
        for m in user_messages:
            content = str(m.get("content", ""))
            user_questions.extend([q.strip() for q in content.split("?") if q.strip()])

        if not user_questions:
            return {"score": 1.0, "note": "No explicit questions detected"}

        # Check if assistant responses contain key terms from questions
        addressed = 0
        for q in user_questions:
            key_terms = set(q.lower().split())
            # Remove common words
            key_terms -= {"the", "a", "an", "is", "are", "was", "were", "what", "how", "why", "when", "where", "who", "can", "you", "please", "tell", "me"}
            if len(key_terms) > 1:
                for resp in assistant_contents:
                    resp_lower = resp.lower()
                    if any(term in resp_lower for term in key_terms):
                        addressed += 1
                        break

        score = addressed / max(len(user_questions), 1)
        return {"score": score, "questions_detected": len(user_questions), "questions_addressed": addressed}

    def _calculate_satisfaction_trend(self, user_contents: list[str]) -> str:
        """Calculate satisfaction trend over the conversation."""
        if len(user_contents) < 3:
            return "insufficient_data"

        positive_keywords = ["thanks", "thank you", "great", "good", "perfect", "excellent", "helpful", "awesome"]
        negative_keywords = ["wrong", "incorrect", "bad", "poor", "useless", "didn't work", "failed", "error", "broken"]

        # Split into first half and second half
        mid = len(user_contents) // 2
        first_half = user_contents[:mid]
        second_half = user_contents[mid:]

        first_positive = sum(1 for c in first_half if any(k in c for k in positive_keywords))
        first_negative = sum(1 for c in first_half if any(k in c for k in negative_keywords))
        second_positive = sum(1 for c in second_half if any(k in c for k in positive_keywords))
        second_negative = sum(1 for c in second_half if any(k in c for k in negative_keywords))

        first_score = first_positive - first_negative
        second_score = second_positive - second_negative

        if second_score > first_score + 1:
            return "improving"
        elif second_score < first_score - 1:
            return "declining"
        else:
            return "stable"
