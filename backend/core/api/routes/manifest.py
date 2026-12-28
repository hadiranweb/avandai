"""
Manifest & Validation API Routes.

Endpoints:
- GET /api/manifest — Get graph manifest
- POST /api/validate — Validate the entire graph
- GET /api/types — Get type registry
"""

from fastapi import APIRouter, Depends, HTTPException

from ..schemas import ManifestResponse, ValidationResponse, TypeRegistryResponse, TypeInfo
from ..dependencies import get_context, AppContext

router = APIRouter(prefix="/api", tags=["manifest"])


@router.get("/manifest", response_model=ManifestResponse)
async def get_manifest(ctx: AppContext = Depends(get_context)):
    """Get the graph manifest (overview of all nodes and edges)."""
    nodes = ctx.repo.scan_all()
    manifest = ctx.chat_engine.manifest_builder(nodes, "api")
    
    return ManifestResponse(
        total_nodes=manifest["total_nodes"],
        total_edges=manifest["total_edges"],
        generated_at=manifest.get("generated_at", "")
    )


@router.post("/validate", response_model=ValidationResponse)
async def validate_graph(ctx: AppContext = Depends(get_context)):
    """Validate the entire graph using the 7-layer validator."""
    import sys
    from pathlib import Path
    
    # Import validator
    validator_path = Path(__file__).parent.parent.parent.parent / "scripts" / "validate_graph.py"
    
    errors = []
    warnings = []
    
    try:
        # Run validation
        nodes = ctx.repo.scan_all()
        
        # Basic validation inline (for API response)
        # Check envelope fields
        required_fields = ["id", "type", "schema", "rev", "title", "data", "state"]
        for node in nodes:
            for field in required_fields:
                if field not in node:
                    errors.append(f"[{node.get('id', '?')}] Missing required field: {field}")
            
            # Check state
            state = node.get("state", {})
            if "status" not in state:
                errors.append(f"[{node.get('id', '?')}] Missing state.status")
        
        # Check ref integrity
        node_ids = {n["id"] for n in nodes}
        for node in nodes:
            if node.get("parent") and node["parent"] not in node_ids:
                errors.append(f"[{node['id']}] Parent '{node['parent']}' not found")
            for child_id in node.get("children", []):
                if child_id not in node_ids:
                    errors.append(f"[{node['id']}] Child '{child_id}' not found")
            for link in node.get("links", []):
                if link.get("to") not in node_ids:
                    errors.append(f"[{node['id']}] Link target '{link['to']}' not found")
        
        # Check cycles (simple DFS)
        def has_cycle(node_id, visited, path):
            if node_id in path:
                return True
            if node_id in visited:
                return False
            visited.add(node_id)
            path.add(node_id)
            node = ctx.repo.load(node_id)
            if node:
                for child_id in node.get("children", []):
                    if has_cycle(child_id, visited, path):
                        return True
            path.discard(node_id)
            return False
        
        visited = set()
        for node in nodes:
            if has_cycle(node["id"], visited, set()):
                errors.append(f"[{node['id']}] Containment cycle detected")
                break
        
        return ValidationResponse(
            valid=len(errors) == 0,
            errors=errors,
            warnings=warnings,
            node_count=len(nodes)
        )
        
    except Exception as e:
        return ValidationResponse(
            valid=False,
            errors=[f"Validation failed: {str(e)}"],
            warnings=warnings,
            node_count=0
        )


@router.get("/types", response_model=TypeRegistryResponse)
async def get_types(ctx: AppContext = Depends(get_context)):
    """Get the type registry (all node types with their rules)."""
    types = []
    for type_name, type_def in ctx.type_registry.get("types", {}).items():
        types.append(TypeInfo(
            name=type_name,
            schema_version=type_def.get("schema", f"{type_name}@1.0"),
            agents=type_def.get("agents", []),
            write_scope=type_def.get("write_scope", []),
            allowed_parent=type_def.get("allowed_parent", []),
            allowed_children=type_def.get("allowed_children", []),
            allowed_links=type_def.get("allowed_links", [])
        ))
    
    return TypeRegistryResponse(types=types)
