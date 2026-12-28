"""
Tool Call Parser.

Converts between:
1. Internal ToolDefinition format (from ScopedChatTools)
2. LLM-specific tool formats (Anthropic, OpenAI)
3. Parsed tool calls from LLM responses

Also provides:
- Validation of tool call arguments against schema
- Safe execution of tool calls
- Error formatting
"""

import json
import re
from typing import Optional
from .provider import ToolDefinition, ToolCall, LLMResponse


class ToolParser:
    """Parses and validates tool calls from LLM responses."""
    
    def __init__(self, tool_definitions: list):
        """
        Initialize with available tool definitions.
        
        Args:
            tool_definitions: List of ToolDefinition objects
        """
        self.tools = {t.name: t for t in tool_definitions}
    
    def validate_tool_call(self, call: ToolCall) -> tuple:
        """
        Validate a tool call against its definition.
        
        Args:
            call: ToolCall to validate
        
        Returns:
            (is_valid, error_message)
        """
        if call.name not in self.tools:
            available = ", ".join(self.tools.keys())
            return False, f"Unknown tool '{call.name}'. Available: {available}"
        
        tool = self.tools[call.name]
        schema = tool.parameters
        
        # Check required fields
        required = schema.get("required", [])
        for field_name in required:
            if field_name not in call.arguments:
                return False, f"Missing required argument '{field_name}' for tool '{call.name}'"
        
        # Check types (basic validation)
        props = schema.get("properties", {})
        for key, value in call.arguments.items():
            if key not in props:
                return False, f"Unknown argument '{key}' for tool '{call.name}'"
            
            expected_type = props[key].get("type")
            if expected_type:
                actual_type = type(value).__name__
                type_map = {
                    "string": "str",
                    "integer": "int",
                    "number": "float",
                    "boolean": "bool",
                    "array": "list",
                    "object": "dict"
                }
                expected_python = type_map.get(expected_type, expected_type)
                if actual_type != expected_python:
                    return False, f"Argument '{key}' should be {expected_type}, got {actual_type}"
        
        return True, None
    
    def parse_from_json(self, json_str: str) -> Optional[ToolCall]:
        """
        Parse a tool call from a JSON string.
        
        Handles formats like:
        - {"tool": "read_node", "args": {"node_id": "CHR_01"}}
        - {"name": "read_node", "arguments": {"node_id": "CHR_01"}}
        - {"tool_call": {"name": "read_node", "arguments": {"node_id": "CHR_01"}}}
        
        Args:
            json_str: JSON string containing a tool call
        
        Returns:
            ToolCall if found, None otherwise
        """
        try:
            data = json.loads(json_str)
        except json.JSONDecodeError:
            return None
        
        # Try different formats
        # Format 1: {"tool": "...", "args": {...}}
        if "tool" in data:
            return ToolCall(
                id=f"parsed_{hash(json_str) % 10000}",
                name=data["tool"],
                arguments=data.get("args", data.get("arguments", {}))
            )
        
        # Format 2: {"name": "...", "arguments": {...}}
        if "name" in data and ("arguments" in data or "args" in data):
            return ToolCall(
                id=f"parsed_{hash(json_str) % 10000}",
                name=data["name"],
                arguments=data.get("arguments", data.get("args", {}))
            )
        
        # Format 3: {"tool_call": {"name": "...", "arguments": {...}}}
        if "tool_call" in data and isinstance(data["tool_call"], dict):
            tc = data["tool_call"]
            return ToolCall(
                id=f"parsed_{hash(json_str) % 10000}",
                name=tc.get("name", ""),
                arguments=tc.get("arguments", tc.get("args", {}))
            )
        
        return None
    
    def extract_tool_call_from_text(self, text: str) -> Optional[ToolCall]:
        """
        Extract a tool call from free-form text that may contain JSON.
        
        Looks for JSON blocks within the text and tries to parse them.
        
        Args:
            text: Text that may contain a tool call
        
        Returns:
            ToolCall if found, None otherwise
        """
        # Try to find JSON blocks
        json_patterns = [
            r'```json\s*(\{[^`]*\})\s*```',  # ```json {...} ```
            r'```\s*(\{[^`]*\})\s*```',       # ``` {...} ```
            r'(\{[^{}]*"tool"\s*:[^{}]*\})',   # {"tool": "...", ...}
            r'(\{[^{}]*"name"\s*:[^{}]*"arguments"[^{}]*\})',  # {"name": "...", "arguments": ...}
        ]
        
        for pattern in json_patterns:
            matches = re.findall(pattern, text, re.DOTALL)
            for match in matches:
                call = self.parse_from_json(match)
                if call:
                    return call
        
        return None
    
    def format_tools_for_prompt(self) -> str:
        """
        Format tool definitions for inclusion in a system prompt.
        
        Returns a human-readable description of available tools.
        """
        lines = ["## Available Tools\n"]
        for tool in self.tools.values():
            lines.append(f"### {tool.name}")
            lines.append(f"**Description:** {tool.description}")
            
            # Format parameters
            props = tool.parameters.get("properties", {})
            required = tool.parameters.get("required", [])
            if props:
                lines.append("**Parameters:**")
                for param_name, param_def in props.items():
                    req = " (required)" if param_name in required else " (optional)"
                    ptype = param_def.get("type", "any")
                    pdesc = param_def.get("description", "")
                    lines.append(f"  - `{param_name}` ({ptype}){req}: {pdesc}")
            
            lines.append("")
        
        return "\n".join(lines)
    
    def format_tool_call_instruction(self) -> str:
        """
        Format instructions for how the LLM should make tool calls.
        
        Returns instruction text for the system prompt.
        """
        tool_names = ", ".join(f"`{name}`" for name in self.tools.keys())
        return f"""## How to Use Tools

To call a tool, respond with a JSON block:
```json
{{"tool": "TOOL_NAME", "args": {{...}}}}
```

Rules:
1. You can call ONE tool per response
2. Wait for the tool result before making another call
3. Explain your reasoning before and after tool calls
4. If no tool is needed, respond with plain text
5. Always validate your arguments match the tool's parameter schema

Available tool names: {tool_names}
"""


def execute_tool_call(call: ToolCall, tool_map: dict) -> dict:
    """
    Execute a validated tool call.
    
    Args:
        call: Validated ToolCall
        tool_map: Dict mapping tool names to callable functions
    
    Returns:
        Tool result as dict, or error dict
    """
    if call.name not in tool_map:
        return {"error": f"Unknown tool: {call.name}"}
    
    try:
        result = tool_map[call.name](**call.arguments)
        return result
    except TypeError as e:
        return {"error": f"Invalid arguments for {call.name}: {e}"}
    except Exception as e:
        return {"error": f"Tool {call.name} failed: {e}"}
