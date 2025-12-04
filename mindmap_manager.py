#!/usr/bin/env python3
"""
mindmap_manager.py

Run this script and use the interactive prompt to continuously update your mind map.

Supported commands (exact formats):
- Add topic: <Category> > <Subcategory> > <Item>
  Example: Add topic: DevOps > Docker > Push error: tag not found

- Update topic: <path> -> <new content>
  Example: Update topic: Projects > The Nexus -> Added docker-compose fix steps

- Remove topic: <path>
  Example: Remove topic: VS Code > Old versions

- Add note: <path> -> <note text>
  Example: Add note: AWS > EC2 -> Remember to check SG inbound rules for port 80

- Export: markdown
- Export: pdf
- Export: png
- show (prints current map)
- help
- quit / exit

This script stores state in 'mindmap.json' and writes 'mindmap.md' after each change.
"""

import json
import logging
import re
import subprocess
from dataclasses import dataclass, field, asdict
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional

# Configure logging
logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)

# Constants
MINDMAP_JSON = Path("mindmap.json")
MINDMAP_MD = Path("mindmap.md")


# Custom Exceptions
class MindmapError(Exception):
    """Base exception for mindmap errors"""
    pass


class PathNotFoundError(MindmapError):
    """Raised when a path doesn't exist"""
    pass


class InvalidCommandError(MindmapError):
    """Raised for invalid commands"""
    pass


# Enums
class ExportFormat(Enum):
    MARKDOWN = "markdown"
    PDF = "pdf"
    PNG = "png"
    MERMAID_MINDMAP = "mermaid-mindmap"
    MERMAID_MMD = "mermaid-mmd"
    GRAPH_LR = "graph"
    GRAPH_PNG = "graph-png"


# Data Classes
@dataclass
class Note:
    text: str
    ts: str = field(default_factory=lambda: now_iso())

    def to_dict(self) -> Dict[str, str]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, str]) -> "Note":
        if isinstance(data, cls):
            return data
        return cls(text=data.get("text", ""), ts=data.get("ts", now_iso()))


@dataclass
class Node:
    content: str = ""
    notes: List[Note] = field(default_factory=list)
    children: Dict[str, "Node"] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "content": self.content,
            "notes": [n.to_dict() for n in self.notes],
            "children": {k: v.to_dict() for k, v in self.children.items()}
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Node":
        # Handle both dict and Node types (backward compat)
        if isinstance(data, cls):
            return data
        
        notes = []
        for n in data.get("notes", []):
            if isinstance(n, dict):
                notes.append(Note.from_dict(n))
            elif isinstance(n, Note):
                notes.append(n)
        
        children = {}
        for k, v in data.get("children", {}).items():
            children[k] = cls.from_dict(v) if isinstance(v, dict) else v
        
        return cls(
            content=data.get("content", ""),
            notes=notes,
            children=children
        )


@dataclass
class Metadata:
    owner: str = "ADARSH"
    last_updated: str = field(default_factory=lambda: now_iso())

    def to_dict(self) -> Dict[str, str]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, str]) -> "Metadata":
        return cls(
            owner=data.get("owner", "ADARSH"),
            last_updated=data.get("last_updated", now_iso())
        )


@dataclass
class MindMap:
    title: str = "ADARSH Knowledge Map"
    metadata: Metadata = field(default_factory=Metadata)
    nodes: Dict[str, Node] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "title": self.title,
            "metadata": self.metadata.to_dict(),
            "nodes": {k: v.to_dict() for k, v in self.nodes.items()}
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MindMap":
        metadata = Metadata.from_dict(data.get("metadata", {}))
        nodes = {k: Node.from_dict(v) for k, v in data.get("nodes", {}).items()}
        return cls(
            title=data.get("title", "ADARSH Knowledge Map"),
            metadata=metadata,
            nodes=nodes
        )


# Path Parser
class PathParser:
    """Handles path parsing and traversal"""

    @staticmethod
    def parse(path: str) -> List[str]:
        """Parse path string into keys, supporting '>' or '/' separators"""
        if ">" in path:
            parts = [p.strip() for p in path.split(">")]
        elif "/" in path:
            parts = [p.strip() for p in path.split("/")]
        else:
            parts = [path.strip()]
        return [p for p in parts if p]

    @staticmethod
    def extract_content(path: str) -> tuple[str, Optional[str]]:
        """Extract path and content if format is 'path: content'"""
        if ":" in path:
            left, right = path.rsplit(":", 1)
            return left, right.strip()
        return path, None

    @staticmethod
    def traverse(nodes: Dict[str, Node], keys: List[str]) -> Node:
        """Traverse to final node, raise PathNotFoundError if not found"""
        node = None
        current = nodes
        for k in keys:
            if k not in current:
                raise PathNotFoundError(f"Path not found: {' > '.join(keys)} (missing '{k}')")
            node = current[k]
            current = node.children
        if node is None:
            raise PathNotFoundError(f"Path not found: {' > '.join(keys)}")
        return node

    @staticmethod
    def ensure_path(nodes: Dict[str, Node], keys: List[str]) -> Node:
        """Create nodes along path if missing, return final node"""
        current = nodes
        for k in keys:
            if k not in current:
                current[k] = Node()
            current = current[k].children
        
        # Backtrack to get the final node
        final = nodes[keys[0]]
        for k in keys[1:]:
            final = final.children[k]
        return final


# Repository (File I/O)
class MindmapRepository:
    """Handles file persistence"""

    def __init__(self, json_file: Path, md_file: Path):
        self.json_file = json_file
        self.md_file = md_file

    def load(self) -> MindMap:
        """Load mindmap from JSON file"""
        if self.json_file.exists():
            with open(self.json_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                return MindMap.from_dict(data)
        return MindMap()

    def save(self, mindmap: MindMap) -> None:
        """Save mindmap to JSON and regenerate markdown"""
        mindmap.metadata.last_updated = now_iso()
        with open(self.json_file, "w", encoding="utf-8") as f:
            json.dump(mindmap.to_dict(), f, indent=2, ensure_ascii=False)
        self._write_markdown(mindmap)

    def _write_markdown(self, mindmap: MindMap) -> None:
        """Generate and write markdown file"""
        md = generate_markdown(mindmap)
        with open(self.md_file, "w", encoding="utf-8") as f:
            f.write(md)


# Utility Functions
def now_iso() -> str:
    """Get current timestamp in ISO format"""
    return datetime.now().isoformat(sep=" ", timespec="seconds")


# Business Logic
class MindmapManager:
    """Manages mindmap operations"""

    def __init__(self, repo: MindmapRepository):
        self.repo = repo
        self.mindmap = repo.load()

    def add_topic(self, path: str) -> str:
        """Add a topic with optional content using format 'path: content'"""
        path_part, content = PathParser.extract_content(path)
        keys = PathParser.parse(path_part)
        
        final_node = PathParser.ensure_path(self.mindmap.nodes, keys)
        if content:
            final_node.content = content
        
        self.repo.save(self.mindmap)
        return f"Added/ensured path: {' > '.join(keys)}"

    def update_topic(self, path: str, new_content: str) -> str:
        """Update content of an existing topic"""
        keys = PathParser.parse(path)
        node = PathParser.traverse(self.mindmap.nodes, keys)
        node.content = new_content
        
        self.repo.save(self.mindmap)
        return f"Updated {' > '.join(keys)}"

    def remove_topic(self, path: str) -> str:
        """Remove a topic and all its children"""
        keys = PathParser.parse(path)
        
        if not keys:
            raise InvalidCommandError("Cannot remove root")
        
        # Navigate to parent and remove
        current = self.mindmap.nodes
        for k in keys[:-1]:
            if k not in current:
                raise PathNotFoundError(f"Path not found: {' > '.join(keys)}")
            current = current[k].children
        
        if keys[-1] not in current:
            raise PathNotFoundError(f"Path not found: {' > '.join(keys)}")
        
        del current[keys[-1]]
        self.repo.save(self.mindmap)
        return f"Removed {' > '.join(keys)}"

    def add_note(self, path: str, note_text: str) -> str:
        """Add a note to an existing topic"""
        keys = PathParser.parse(path)
        node = PathParser.traverse(self.mindmap.nodes, keys)
        node.notes.append(Note(text=note_text))
        
        self.repo.save(self.mindmap)
        return f"Added note to {' > '.join(keys)}"

    def save(self) -> None:
        """Save current state"""
        self.repo.save(self.mindmap)


# Markdown Generation
def escape_mermaid(s: str) -> str:
    """Escape special characters for Mermaid diagrams"""
    return s.replace('"', '\\"').replace("[", "\\[").replace("]", "\\]")


def generate_markdown(mindmap: MindMap) -> str:
    """Generate markdown representation with outlines and Mermaid diagrams"""
    md = []
    md.append(f"# {mindmap.title}\n")
    md.append(f"_Last updated: {mindmap.metadata.last_updated}_\n\n")

    md.append("## Hierarchical Outline\n\n")

    def write_outline(node_dict: Dict[str, Node], depth: int = 0) -> List[str]:
        lines = []
        for key, node in node_dict.items():
            indent = "  " * depth
            lines.append(f"{indent}- **{key}**")
            
            if node.content:
                lines.append(f"{indent}  - Content: {node.content}")
            
            for note in node.notes:
                lines.append(f"{indent}  - Note ({note.ts}): {note.text}")
            
            if node.children:
                lines.extend(write_outline(node.children, depth + 1))
        
        return lines

    md.extend(f"{line}\n" for line in write_outline(mindmap.nodes))

    # Mermaid diagrams
    md.append("\n---\n\n## Mermaid Diagrams\n\n")
    md.append("### Simple Node Diagram\n\n")
    md.append("```mermaid\ngraph LR\n")
    md.append(f'    A["{mindmap.title}"]\n')

    for k in mindmap.nodes.keys():
        md.append(f'    A --> "{escape_mermaid(k)}"\n')
    md.append("```\n\n")

    md.append("### Hierarchical Tree (TD)\n\n")
    md.append("```mermaid\ngraph TD\n")
    md.append(f'    Root["{mindmap.title}"]\n')
    
    counter = {"n": 0}

    def uid() -> str:
        counter["n"] += 1
        return f"N{counter['n']}"

    def traverse_for_mermaid(children: Dict[str, Node], parent_id: str) -> List[str]:
        lines = []
        for key, node in children.items():
            id_ = uid()
            lines.append(f'    {id_}["{escape_mermaid(key)}"]')
            lines.append(f'    {parent_id} --> {id_}')
            if node.children:
                lines.extend(traverse_for_mermaid(node.children, id_))
        return lines

    md.extend(f"{line}\n" for line in traverse_for_mermaid(mindmap.nodes, "Root"))
    md.append("```\n\n")

    return "".join(md)


def generate_mermaid_mindmap(mindmap: MindMap) -> str:
    """Generate Mermaid mindmap syntax from the mindmap structure"""
    lines = []
    lines.append("mindmap")
    lines.append(f"  root(({escape_mermaid(mindmap.title)}))")
    
    def traverse_mindmap(children: Dict[str, Node], indent: int = 2) -> List[str]:
        result = []
        for key, node in children.items():
            prefix = "  " * indent
            # Add node with content if available
            if node.content:
                result.append(f'{prefix}{escape_mermaid(key)}: {escape_mermaid(node.content)}')
            else:
                result.append(f'{prefix}{escape_mermaid(key)}')
            
            # Add notes as child items if present
            for note in node.notes:
                note_prefix = "  " * (indent + 1)
                result.append(f'{note_prefix}📝 {escape_mermaid(note.text)}')
            
            # Recurse into children
            if node.children:
                result.extend(traverse_mindmap(node.children, indent + 1))
        
        return result
    
    lines.extend(traverse_mindmap(mindmap.nodes))
    return "\n".join(lines)


def write_mermaid_mindmap(mindmap: MindMap, output_file: Path) -> None:
    """Write Mermaid mindmap to .mmd file"""
    mmd = generate_mermaid_mindmap(mindmap)
    with open(output_file, "w", encoding="utf-8") as f:
        f.write(mmd)


def generate_graph_lr(mindmap: MindMap) -> str:
    """Generate clean LR graph syntax (minimal style like your example)"""
    lines = []
    lines.append("graph LR")
    lines.append(f'    A["{mindmap.title}"]')
    
    # Build a mapping of node names to safe IDs
    node_map = {}
    counter = {"id": 0}
    
    def get_node_id(name: str) -> str:
        if name not in node_map:
            counter["id"] += 1
            node_map[name] = f"N{counter['id']}" if counter["id"] > 1 else "A"
        return node_map[name]
    
    # Pre-populate root
    get_node_id(mindmap.title)
    
    # First level connections with labels
    for category in mindmap.nodes.keys():
        cat_id = get_node_id(category)
        lines.append(f'    A --> {cat_id}["{category}"]')
    
    # All subsequent connections
    def traverse_connections(parent_name: str, node_dict: Dict[str, Node]) -> List[str]:
        result = []
        parent_id = get_node_id(parent_name)
        for key, node in node_dict.items():
            node_id = get_node_id(key)
            result.append(f'    {parent_id} --> {node_id}["{key}"]')
            if node.children:
                result.extend(traverse_connections(key, node.children))
        return result
    
    for category, node in mindmap.nodes.items():
        if node.children:
            lines.extend(traverse_connections(category, node.children))
    
    return "\n".join(lines)


def write_graph_lr(mindmap: MindMap, output_file: Path) -> None:
    """Write clean LR graph to .mmd file"""
    graph = generate_graph_lr(mindmap)
    with open(output_file, "w", encoding="utf-8") as f:
        f.write(graph)
def export_pdf(markdown_file: Path, output_file: Path) -> bool:
    """Export markdown to PDF using pandoc"""
    try:
        subprocess.run(["pandoc", str(markdown_file), "-o", str(output_file)], check=True)
        logger.info(f"Exported {output_file}")
        return True
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        logger.error(f"PDF export failed: {e}")
        return False


def export_png_from_mermaid(md_file: Path, output_file: Path) -> bool:
    """Export Mermaid diagram to PNG using mmdc"""
    try:
        with open(md_file, "r", encoding="utf-8") as f:
            text = f.read()
        
        match = re.search(r"```mermaid(.*?)```", text, flags=re.S)
        if not match:
            logger.error("No mermaid diagram found in markdown")
            return False
        
        mermaid_text = match.group(1)
        tmp = Path("tmp_mermaid.mmd")
        
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(mermaid_text)
        
        subprocess.run(["mmdc", "-i", str(tmp), "-o", str(output_file)], check=True)
        tmp.unlink()
        logger.info(f"Exported {output_file}")
        return True
    except Exception as e:
        logger.error(f"PNG export failed: {e}")
        return False


def export_png_from_mermaid_file(mmd_file: Path, output_file: Path) -> bool:
    """Export .mmd Mermaid file to PNG using mmdc"""
    try:
        subprocess.run(["mmdc", "-i", str(mmd_file), "-o", str(output_file)], check=True)
        logger.info(f"Exported {output_file}")
        return True
    except Exception as e:
        logger.error(f"PNG export from mindmap failed: {e}")
        return False


def repl():
    """Interactive REPL for mindmap management"""
    repo = MindmapRepository(MINDMAP_JSON, MINDMAP_MD)
    manager = MindmapManager(repo)
    
    print("Mind Map Manager — REPL mode. Type 'help' for commands.")
    print(f"Loaded map: {manager.mindmap.title} | Nodes: {len(manager.mindmap.nodes)}")
    
    while True:
        try:
            raw = input("mm> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nExiting — saving and quitting.")
            manager.save()
            break
        
        if not raw:
            continue
        
        low = raw.lower()

        try:
            # Help and info commands
            if low == "help":
                print_help()
                continue
            
            if low == "show":
                print(json.dumps(manager.mindmap.to_dict(), indent=2, ensure_ascii=False))
                continue
            
            if low in ("quit", "exit"):
                manager.save()
                print("Saved. Goodbye.")
                break

            # Add topic
            if raw.startswith("Add topic:"):
                rest = raw[len("Add topic:"):].strip()
                msg = manager.add_topic(rest)
                print(msg)
                continue

            # Update topic
            if raw.startswith("Update topic:"):
                rest = raw[len("Update topic:"):].strip()
                if "->" not in rest:
                    print("Use format: Update topic: <path> -> <new content>")
                    continue
                path, content = rest.split("->", 1)
                msg = manager.update_topic(path.strip(), content.strip())
                print(msg)
                continue

            # Remove topic
            if raw.startswith("Remove topic:"):
                rest = raw[len("Remove topic:"):].strip()
                msg = manager.remove_topic(rest)
                print(msg)
                continue

            # Add note
            if raw.startswith("Add note:"):
                rest = raw[len("Add note:"):].strip()
                if "->" not in rest:
                    print("Use format: Add note: <path> -> <note text>")
                    continue
                path, note = rest.split("->", 1)
                msg = manager.add_note(path.strip(), note.strip())
                print(msg)
                continue

            # Export
            if raw.startswith("Export:"):
                kind = raw[len("Export:"):].strip().lower()
                manager.save()
                
                try:
                    if kind == "markdown" or kind == "md":
                        print(f"Wrote {MINDMAP_MD}")
                    elif kind == "pdf":
                        if export_pdf(MINDMAP_MD, Path("mindmap.pdf")):
                            print("Exported mindmap.pdf")
                        else:
                            print("Failed: Install 'pandoc' and ensure it's in PATH.")
                    elif kind == "png":
                        if export_png_from_mermaid(MINDMAP_MD, Path("mindmap.png")):
                            print("Exported mindmap.png")
                        else:
                            print("Failed: Install 'mmdc' (mermaid-cli) and ensure it's in PATH.")
                    elif kind == "mermaid-mindmap" or kind == "mermaid-mm":
                        mmd_file = Path("mindmap.mmd")
                        write_mermaid_mindmap(manager.mindmap, mmd_file)
                        print(f"Wrote {mmd_file}")
                    elif kind == "mermaid-mindmap-png" or kind == "mermaid-mm-png":
                        mmd_file = Path("mindmap.mmd")
                        write_mermaid_mindmap(manager.mindmap, mmd_file)
                        if export_png_from_mermaid_file(mmd_file, Path("mindmap_mm.png")):
                            print("Exported mindmap_mm.png")
                        else:
                            print("Failed: Install 'mmdc' (mermaid-cli) and ensure it's in PATH.")
                    elif kind == "graph" or kind == "graph-lr":
                        graph_file = Path("mindmap_graph.mmd")
                        write_graph_lr(manager.mindmap, graph_file)
                        print(f"Wrote {graph_file}")
                    elif kind == "graph-png" or kind == "graph-lr-png":
                        graph_file = Path("mindmap_graph.mmd")
                        write_graph_lr(manager.mindmap, graph_file)
                        if export_png_from_mermaid_file(graph_file, Path("mindmap_graph.png")):
                            print("Exported mindmap_graph.png")
                        else:
                            print("Failed: Install 'mmdc' (mermaid-cli) and ensure it's in PATH.")
                    else:
                        print(f"Unknown format: {kind}")
                except ValueError:
                    print(f"Unknown format: {kind}")
                continue

            # Unrecognized
            print("Unrecognized command. Type 'help' for usage.")
        
        except MindmapError as e:
            logger.error(f"Error: {e}")
        except Exception as e:
            import traceback
            logger.error(f"Unexpected error: {e}")
            traceback.print_exc()


def print_help():
    """Print help message"""
    help_text = """
Commands (exact formats):
- Add topic: <Category> > <Subcategory> > <Item>
  Example: Add topic: DevOps > Docker > Push error: tag not found

- Update topic: <path> -> <new content>
  Example: Update topic: Projects > The Nexus -> Added docker-compose fix steps

- Remove topic: <path>
  Example: Remove topic: VS Code > Old versions

- Add note: <path> -> <note text>
  Example: Add note: AWS > EC2 -> Remember to check SG inbound rules for port 80

Export Formats:
- Export: markdown         (standard markdown with outlines & diagrams)
- Export: pdf              (requires pandoc)
- Export: png              (PNG from markdown graphs, requires mmdc)
- Export: mermaid-mindmap  (native Mermaid mindmap syntax .mmd file)
- Export: mermaid-mindmap-png  (PNG from Mermaid mindmap, requires mmdc)
- Export: graph            (clean LR graph .mmd file - minimal style)
- Export: graph-png        (PNG from LR graph, requires mmdc)

- show  (dump raw JSON)
- help
- quit / exit
    """
    print(help_text)


if __name__ == "__main__":
    repl()
