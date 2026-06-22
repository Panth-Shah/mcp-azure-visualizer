"""Reference-architecture rendering pipeline.

A declarative :class:`~azure_diagram_mcp.model.ArchitectureModel` is turned into
positioned geometry by the shared CAF :mod:`layout_engine`, then emitted as SVG
(:mod:`svg_renderer`), editable VSDX (:mod:`vsdx_writer`), or -- on Windows with
Visio installed -- stencil-native VSDX (:mod:`visio_com`). :mod:`router` ties the
formats together and is the single entry point used by the MCP tools.
"""
