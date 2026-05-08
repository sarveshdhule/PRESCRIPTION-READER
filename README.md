# Prescription Reader

## Project Overview
This project is an AI-powered web application that helps users decipher handwritten doctor's prescriptions. Users upload an image of the prescription, and the app extracts the text (e.g., medicine names, dosages) using Optical Character Recognition (OCR). It then generates a clean, readable image with the extracted text neatly formatted on a white canvas in English. This solves the common problem of unreadable handwriting, making it easier to understand medications.

### Key Features
- **Image Upload and Processing**: Supports JPG, PNG, etc.
- **OCR Extraction**: Uses Tesseract OCR with image preprocessing (grayscale, thresholding) for improved accuracy.
- **Output Generation**: Creates a new image with clear text; optionally fetches additional info on medicines via PubChem.
- **Deployment**: Built as a Streamlit web app for easy access.
- **Development**: Includes a Jupyter Notebook for testing and iteration.

### Tech Stack
- Python 3.10+
- Streamlit for the web interface
- PyTesseract and OpenCV for OCR and image processing
- Pillow for image generation
- PubChemPy (optional) for medicine details

### Installation
1. Clone the repo: `git clone https://github.com/muzamal478/prescription-reader.git`
2. Install Tesseract OCR:
   - Windows: Download from [UB-Mannheim/tesseract](https://github.com/UB-Mannheim/tesseract/wiki)
   - macOS: `brew install tesseract`
   - Linux: `sudo apt install tesseract-ocr`
3. Create and activate a virtual environment: `python -m venv venv` then `source venv/bin/activate`
4. Install dependencies: `pip install -r requirements.txt`

### Usage
#### Local Development (Jupyter Notebook)
1. Run `jupyter notebook prescription_reader.ipynb`
2. Upload a test image in the notebook and run cells to see extraction and output.

#### Web App (Streamlit)
1. Run `streamlit run app.py`
2. Open the browser URL (usually http://localhost:8501)
3. Upload a prescription image.
4. View the extracted text and download the readable output image.

#### Example
- Input: Handwritten prescription image.
- Output: White canvas image with text like:
- Medicine 1: Aspirin - Dosage: 500mg
- Medicine 2: Paracetamol - Dosage: 1 tablet daily

(With optional PubChem details like "Aspirin is a salicylate used to treat pain and inflammation.")

### Accuracy Notes
- Handwriting OCR accuracy depends on image quality (clear, high-res). Preprocessing helps, but for 100% accuracy, review outputs manually.
- Test with multiple images for best results.

### Deployment on Streamlit Sharing
1. Push the repo to GitHub.
2. Go to [share.streamlit.io](https://share.streamlit.io), connect GitHub, select this repo and `app.py`.
3. Share the live URL!

### Contributing
Feel free to fork and submit PRs for improvements, e.g., better ML models for handwriting.

### License
MIT License

### Author
Muzamil Asghar  
LinkedIn: [muzamalasgharofficial](https://www.linkedin.com/in/muzamalasgharofficial/)  
GitHub: [muzamal478](https://github.com/muzamal478)

#AI #MachineLearning #OCR #HealthTech #Python #Streamlit 🚀