# Vendored deform-convolution ONNX exporter

`deform_conv2d_onnx_exporter.py` is an LF-normalized copy of:

- repository: <https://github.com/masamitsu-murase/deform_conv2d_onnx_exporter>
- revision: `ed84d9114b4ab17c5e0a5dc8a412c0d57743a402`
- upstream path: `src/deform_conv2d_onnx_exporter.py`
- upstream raw-file SHA-256: `4856926c0d55ecd1185e21f8056f76670c25603e71f96b98c6b12d263de721ba`
- vendored LF-normalized SHA-256: `ff32f6d3569252e901877974b5f7a7f9df04897193bfeeb336a7cc4c588631de`
- upstream version: `1.2.0`

It is vendored because that revision's `setup.py` contains the invalid modern PEP 440 specifier `python_requires='>=3.6.*, <4'`. Current isolated Python builders therefore reject the package metadata. The module is retained unmodified apart from LF normalization; BG Destroyer's fixed-shape fallback is applied as an in-memory monkey patch by `export_tools/model.py`.

## License

MIT License

Copyright 2021 Masamitsu MURASE

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
