"""
Context Builder: Builds minimal scoped context for a chat session.

Principle: LLM gets only what it needs for the focused node, not the whole project.
- The target node
- Its parent + children
- Nodes it links to
- Nodes that link to it (incoming)
- Relevant global rules (lighting, camera, palette, sound, materials)
"""

from typing import Optional
import json


class ContextBuilder:
    """Builds scoped context for a node-focused chat session."""
    
    def __init__(self, repo, type_registry: dict):
        self.repo = repo
        self.registry = type_registry
    
    def build_context(self, node_id: str, max_neighbors: int = 10) -> dict:
        """
        Build minimal context for a chat session focused on a node.
        
        Returns:
            dict with:
            - target: the focused node
            - parent: parent node (if any)
            - children: list of child nodes
            - outgoing: nodes this node links to
            - incoming: nodes that link to this node
            - global_rules: relevant lighting/camera/palette/sound/material nodes
        """
        target = self.repo.load(node_id)
        if not target:
            return {"error": f"Node {node_id} not found"}
        
        context = {
            "target": target,
            "parent": None,
            "children": [],
            "outgoing": [],
            "incoming": [],
            "global_rules": []
        }
        
        # Parent
        if target.get("parent"):
            context["parent"] = self.repo.load(target["parent"])
        
        # Children
        for child_id in target.get("children", []):
            child = self.repo.load(child_id)
            if child:
                context["children"].append(child)
        
        # Outgoing links
        for link in target.get("links", []):
            linked = self.repo.load(link["to"])
            if linked:
                context["outgoing"].append({
                    "relation": link["rel"],
                    "node": linked
                })
        
        # Incoming links (scan all nodes)
        all_nodes = self.repo.scan_all()
        for node in all_nodes:
            if node["id"] == node_id:
                continue
            for link in node.get("links", []):
                if link["to"] == node_id:
                    context["incoming"].append({
                        "relation": link["rel"],
                        "node": node
                    })
                    break
        
        # Global rules: find lighting, camera, palette, sound, material nodes
        rule_types = {"lighting", "camera_rule", "palette", "sound_rule", "material"}
        for node in all_nodes:
            if node["type"] in rule_types and node["id"] != node_id:
                context["global_rules"].append(node)
        
        # Limit neighbors
        if len(context["children"]) > max_neighbors:
            context["children"] = context["children"][:max_neighbors]
        if len(context["outgoing"]) > max_neighbors:
            context["outgoing"] = context["outgoing"][:max_neighbors]
        if len(context["incoming"]) > max_neighbors:
            context["incoming"] = context["incoming"][:max_neighbors]
        
        return context
    
    def format_for_llm(self, context: dict) -> str:
        """Format context as a readable string for LLM consumption."""
        lines = []
        
        target = context["target"]
        lines.append(f"# Target Node: {target['id']} ({target['type']})")
        lines.append(f"Title: {target['title']}")
        lines.append(f"Status: {target['state']['status']} | Locked: {target['state']['locked']} | Rev: {target['rev']}")
        lines.append(f"Summary: {target['summary']}")
        lines.append(f"Data: {json.dumps(target['data'], ensure_ascii=False, indent=2)}")
        lines.append(f"Provenance: {json.dumps(target['provenance'], ensure_ascii=False)}")
        lines.append("")
        
        if context["parent"]:
            p = context["parent"]
            lines.append(f"## Parent: {p['id']} ({p['type']}) — {p['title']}")
            lines.append("")
        
        if context["children"]:
            lines.append("## Children")
            for c in context["children"]:
                lines.append(f"  - {c['id']} ({c['type']}): {c['title']} [status: {c['state']['status']}]")
            lines.append("")
        
        if context["outgoing"]:
            lines.append("## Outgoing Links")
            for o in context["outgoing"]:
                n = o["node"]
                lines.append(f"  - {o['relation']} → {n['id']} ({n['type']}): {n['title']}")
            lines.append("")
        
        if context["incoming"]:
            lines.append("## Incoming Links (Referenced By)")
            for i in context["incoming"]:
                n = i["node"]
                lines.append(f"  - {n['id']} ({n['type']}): {n['title']} — via {i['relation']}")
            lines.append("")
        
        if context["global_rules"]:
            lines.append("## Relevant Global Rules")
            for r in context["global_rules"]:
                lines.append(f"  - {r['id']} ({r['type']}): {r['title']}")
                # Include key data fields
                key_data = {}
                for k, v in r["data"].items():
                    if isinstance(v, (str, int, float, bool)):
                        key_data[k] = v
                if key_data:
                    lines.append(f"    {json.dumps(key_data, ensure_ascii=False)}")
            lines.append("")
        
        return "\n".join(lines)
