# Embedding model provenance

- Original model: Google EmbeddingGemma (308M parameters), https://huggingface.co/google/embeddinggemma-300m
- Distributed conversion: https://huggingface.co/onnx-community/embeddinggemma-300m-ONNX
- The installed `embedding_model.py` records the pinned revision and the
  SHA-256 checksums of the tokenizer, ONNX graph and external weights.
- Conversion/modification notice: the upstream ONNX-community derivative converts
the original model to ONNX and quantizes its matrix weights to Q4. This plugin
uses its `onnx/model_q4.onnx` and external `model_q4.onnx_data` without modifying
those files. Exported `sentence_embedding` includes the trained embedding pipeline.
- The service checks all three hashes before loading. Raw768-dimensional output
is truncated and L2-normalized by the MCP client to the selected supported size.
- CPU runtime: ONNX Runtime1.30.0, Microsoft, MIT license; installed as a separate
Python dependency with its own package license. Other Python dependencies retain
their package licenses, included by their distributions.

The included Google documents were retrieved from their official URLs on2026-10-04.
The Q4 conversion remains subject to the Gemma Terms, not the plugin's MIT license.
