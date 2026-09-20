# AI-Based Document Assistant

A Python application that extracts text from PDFs and images using OCR and optionally summarizes the extracted content with the OpenAI API.

## Features
- Extract text from PDF files using PyMuPDF.
- Extract text from images using Tesseract OCR.
- Save extracted text to a `.txt` file.
- Optional AI summarization using the OpenAI API.
- Works from the command line and is easy to extend into a web app.

## Tech Stack
Python, PyMuPDF, Tesseract OCR, Pytesseract, OpenAI API.

## Setup

1. Install Python 3.10+.
2. Install Tesseract OCR separately:
   - Windows: install Tesseract and add its installation folder to PATH.
   - Linux: `sudo apt install tesseract-ocr`
   - macOS: `brew install tesseract`
3. Create a virtual environment:
   ```bash
   python -m venv .venv
   ```
4. Activate it and install:
   ```bash
   pip install -r requirements.txt
   ```
5. Optional AI summarization:
   ```bash
   set OPENAI_API_KEY=your_key_here
   ```
   On macOS/Linux:
   ```bash
   export OPENAI_API_KEY=your_key_here
   ```

## Run

```bash
python app.py sample.pdf
```

For an image:
```bash
python app.py invoice.jpg
```

To request an AI summary:
```bash
python app.py sample.pdf --summarize
```

The extracted text is saved beside the input file with `_extracted.txt`.
