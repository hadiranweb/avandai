"""
LLM Provider Abstraction Layer.

Supports:
- AnthropicProvider (Claude) — primary
- MockProvider — for testing without API key

Design:
- Unified interface: chat(messages, tools) → response
- Tool definitions in a standard format
- Structured response: text + optional tool calls
"""

import os
import json
import re
from typing import Optional
from dataclasses import dataclass, field
from abc import ABC, abstractmethod


@dataclass
class ToolDefinition:
    """A tool definition the LLM can call."""
    name: str
    description: str
    parameters: dict  # JSON Schema for parameters


@dataclass
class ToolCall:
    """A parsed tool call from the LLM response."""
    id: str
    name: str
    arguments: dict


@dataclass
class LLMResponse:
    """Structured response from the LLM."""
    text: str
    tool_calls: list = field(default_factory=list)  # list[ToolCall]
    stop_reason: str = ""  # "end_turn", "tool_use", "max_tokens"
    usage: dict = field(default_factory=dict)  # {"input_tokens": ..., "output_tokens": ...}
    
    @property
    def has_tool_calls(self) -> bool:
        return len(self.tool_calls) > 0


class LLMProvider(ABC):
    """Abstract base class for LLM providers."""
    
    @abstractmethod
    def chat(self, messages: list, tools: list = None, 
             system_prompt: str = None, max_tokens: int = 4096) -> LLMResponse:
        """
        Send a chat request to the LLM.
        
        Args:
            messages: List of {"role": "user"|"assistant", "content": str}
            tools: List of ToolDefinition objects
            system_prompt: System prompt for the LLM
            max_tokens: Maximum output tokens
        
        Returns:
            LLMResponse with text and optional tool calls
        """
        pass
    
    @abstractmethod
    def name(self) -> str:
        """Provider name."""
        pass


class AnthropicProvider(LLMProvider):
    """Anthropic Claude provider."""
    
    def __init__(self, api_key: str = None, model: str = "claude-sonnet-4-20250514"):
        """
        Initialize Anthropic provider.
        
        Args:
            api_key: Anthropic API key (defaults to ANTHROPIC_API_KEY env var)
            model: Model name (default: claude-sonnet-4-20250514)
        """
        import anthropic
        self.api_key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        if not self.api_key:
            raise ValueError("ANTHROPIC_API_KEY not set. Pass api_key or set environment variable.")
        self.model = model
        self.client = anthropic.Anthropic(api_key=self.api_key)
    
    def name(self) -> str:
        return f"anthropic:{self.model}"
    
    def chat(self, messages: list, tools: list = None,
             system_prompt: str = None, max_tokens: int = 4096) -> LLMResponse:
        """Send chat request to Claude."""
        import anthropic
        
        # Convert tools to Anthropic format
        anthropic_tools = None
        if tools:
            anthropic_tools = []
            for tool in tools:
                anthropic_tools.append({
                    "name": tool.name,
                    "description": tool.description,
                    "input_schema": tool.parameters
                })
        
        # Build messages for Anthropic API
        api_messages = []
        for msg in messages:
            api_messages.append({
                "role": msg["role"],
                "content": msg["content"]
            })
        
        # Make the API call
        kwargs = {
            "model": self.model,
            "max_tokens": max_tokens,
            "messages": api_messages,
        }
        if system_prompt:
            kwargs["system"] = system_prompt
        if anthropic_tools:
            kwargs["tools"] = anthropic_tools
        
        response = self.client.messages.create(**kwargs)
        
        # Parse response
        text_parts = []
        tool_calls = []
        
        for block in response.content:
            if block.type == "text":
                text_parts.append(block.text)
            elif block.type == "tool_use":
                tool_calls.append(ToolCall(
                    id=block.id,
                    name=block.name,
                    arguments=block.input
                ))
        
        return LLMResponse(
            text="\n".join(text_parts),
            tool_calls=tool_calls,
            stop_reason=response.stop_reason,
            usage={
                "input_tokens": response.usage.input_tokens,
                "output_tokens": response.usage.output_tokens
            }
        )


class MockProvider(LLMProvider):
    """Mock provider for testing. Responds with pre-programmed or rule-based responses."""
    
    def __init__(self, responses: list = None):
        """
        Initialize mock provider.
        
        Args:
            responses: Optional list of pre-programmed LLMResponse objects.
                       If provided, returns them in order. If exhausted, uses rules.
        """
        self.responses = responses or []
        self.call_count = 0
        self.history = []  # Track all calls for assertions
    
    def name(self) -> str:
        return "mock"
    
    def chat(self, messages: list, tools: list = None,
             system_prompt: str = None, max_tokens: int = 4096) -> LLMResponse:
        """Return pre-programmed or rule-based response."""
        self.call_count += 1
        self.history.append({
            "messages": messages,
            "tools": [t.name for t in tools] if tools else [],
            "system_prompt": system_prompt
        })
        
        # If we have pre-programmed responses, use them
        if self.call_count <= len(self.responses):
            return self.responses[self.call_count - 1]
        
        # Rule-based fallback
        last_msg = messages[-1]["content"] if messages else ""
        
        # Detect tool call patterns in user message
        tool_call_match = re.search(r'\{[^{}]*"tool"\s*:\s*"([^"]+)"[^{}]*\}', last_msg)
        if tool_call_match and tools:
            tool_name = tool_call_match.group(1)
            # Find matching tool
            matching_tool = next((t for t in tools if t.name == tool_name), None)
            if matching_tool:
                # Generate default arguments
                args = self._generate_default_args(matching_tool)
                return LLMResponse(
                    text=f"I'll use the {tool_name} tool.",
                    tool_calls=[ToolCall(
                        id=f"mock_{self.call_count}",
                        name=tool_name,
                        arguments=args
                    )],
                    stop_reason="tool_use"
                )
        
        # Default: provide a text response
        return LLMResponse(
            text=f"Based on my analysis of this node, I recommend reviewing the current state. The data looks consistent with the project's creative vision.",
            tool_calls=[],
            stop_reason="end_turn"
        )
    
    def _generate_default_args(self, tool: ToolDefinition) -> dict:
        """Generate default arguments for a tool based on its schema."""
        args = {}
        props = tool.parameters.get("properties", {})
        required = tool.parameters.get("required", [])
        
        for key in required:
            prop = props.get(key, {})
            prop_type = prop.get("type", "string")
            if prop_type == "string":
                args[key] = "MOCK_VALUE"
            elif prop_type == "array":
                args[key] = []
            elif prop_type == "object":
                args[key] = {}
            elif prop_type == "integer":
                args[key] = 0
            elif prop_type == "boolean":
                args[key] = True
        
        return args
    
    def reset(self):
        """Reset call count and history."""
        self.call_count = 0
        self.history.clear()


def create_provider(provider_type: str = "auto", **kwargs) -> LLMProvider:
    """
    Factory function to create an LLM provider.
    
    Args:
        provider_type: "anthropic", "mock", or "auto" (tries env vars)
        **kwargs: Passed to the provider constructor
    
    Returns:
        LLMProvider instance
    """
    if provider_type == "auto":
        if os.environ.get("ANTHROPIC_API_KEY"):
            return AnthropicProvider(**kwargs)
        else:
            print("⚠️  No ANTHROPIC_API_KEY found. Using MockProvider.")
            return MockProvider()
    elif provider_type == "anthropic":
        return AnthropicProvider(**kwargs)
    elif provider_type == "mock":
        return MockProvider(**kwargs)
    else:
        raise ValueError(f"Unknown provider type: {provider_type}")
