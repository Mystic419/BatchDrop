# Third-party software

The MIT license in LICENSE applies to BatchDrop's own code. The Windows download includes the following separately licensed components. Paths below are relative to the extracted BatchDrop folder.

| Component | License and attribution files |
| --- | --- |
| Python 3.14.2 and bundled libraries | app/python/LICENSE.txt |
| Tcl and Tk | app/python/tcl/tk8.6/license.terms and Python notices |
| Pillow 12.1.1 | app/python/pillow-12.1.1.dist-info/licenses/LICENSE |
| pywin32 311 | app/python/pywin32-license.txt |
| Python MCP SDK and dependencies | Individual package metadata and licenses in app/python under *.dist-info |
| Node.js 24.13.0 and bundled libraries | app/node/LICENSE.txt |
| Civitai MCP server 0.2.0 and bundled dependencies | app/civitai-mcp-server/LICENSE and NOTICES.txt |

BatchDrop bundles the [Civitai MCP server](https://github.com/civitai/civitai-mcp-server/tree/2f2bd7472e83ee20e37687a9c51039034d44fb61) with its dependencies and a compatibility shim. See NOTICES.txt in the server directory for the build details.

The [llama.cpp runtime](https://github.com/ggml-org/llama.cpp/releases/tag/b12843) and [caption model](https://huggingface.co/mradermacher/Huihui-Qwen3.5-4B-abliterated-GGUF/tree/9d3aebb998fcf084086a3d1c60c31035fcfbf8e1) are optional downloads with their own terms. They are excluded from this ZIP.

BatchDrop is an independent project. Civitai does not sponsor or maintain it.
