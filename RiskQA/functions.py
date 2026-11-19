import PyPDF2
import re
import json
from mistralai import Mistral
from .compliance import compliance_table, create_collection
import pandas as pd
from .constants import question_1, question_2, question_3, question_4, question_5, question6, prompt, prompt_risk
from dotenv import load_dotenv, find_dotenv
import os
import time
import logging


# Logging configuration
log_dir = "./"
log_file = os.path.join(log_dir, "audit_logs.log")
if not os.path.exists(log_dir):
    os.makedirs(log_dir)
logger = logging.getLogger("SEFAAudit")
logger.setLevel(logging.INFO)
logger.handlers.clear()
fh = logging.FileHandler(log_file, mode='a')
fh.setFormatter(logging.Formatter('%(asctime)s - %(levelname)s - %(message)s'))
logger.addHandler(fh)
logger.propagate = False

# Load environment variables from .env file
load_dotenv(find_dotenv())
mistral_api_key = os.getenv("MISTRAL_API_KEY")  # Default to provided key if not in env
mistral_model = "mistral-large-2411"

def initialize_huggingface():
    """Initialize the Mistral client."""
    client = Mistral(api_key=mistral_api_key)
    return client

def get_huggingface_response(chatbot, prompt, q_n):
    time.sleep(2)
    print("**Delay")
    """Get a response from the Mistral model."""
    messages = [{"role": "user", "content": prompt}]
    completion = chatbot.chat.complete(
        model=mistral_model,
        messages=messages,
        max_tokens=20992  # Adjust as needed
    )
    logger.info(f"Response for {q_n}: {completion.choices[0].message.content}")
    return completion.choices[0].message.content

def get_compliance_db(compliance_file, year):
    """
    Retrieve the compliance table and ChromaDB collection for the given year.
    
    Args:
        compliance_file (str): Path to the compliance PDF.
        year (str): Compliance year (e.g., '2024').
    
    Returns:
        tuple: (compliance_table, collection_pdf)
    """
    # Create or load ChromaDB collection
    collection_pdf = create_collection(year)
    
    # Get compliance table (with CSV check)
    table, compliance_toc = compliance_table(compliance_file, collection_pdf, year)
    
    return table, compliance_toc, collection_pdf

def get_high_riskALN(table):
    """Extract high-risk ALN numbers from the compliance table."""
    try:
        if table is None or table.empty or 'ALN' not in table.columns:
            return []
        
        # Assume high-risk ALNs are marked in a specific column, e.g., 'Risk' or 'Higher Risk'
        high_risk_aln = table['ALN'].tolist()
        return high_risk_aln
    except Exception as e:
        return []

def extract_text_from_pdf(file, password=None):
    """Extract text from a PDF file."""
    reader = PyPDF2.PdfReader(file)
    text = ""
    for page in reader.pages:
        text += page.extract_text() + "\n"
    return text

def extract_section(text):
    """Extract the section between 'Identification of major programs' and 'SECTION II'."""
    pattern = r"Financial Statements:?\nType of audito(.*?)Dollar threshold "
    match = re.search(pattern, text, re.DOTALL | re.IGNORECASE)
    section_text = "Type of audito"
    if match:
        section_text += match.group(1)
        print(section_text)
        return section_text
    return ""

def extract_federal_numbers(text):
    """Extract the federal numbers from 'Identification of major programs' to 'Dollar threshold'."""
    pattern = r"Identification of major(.*?)Dollar threshold "
    match = re.search(pattern, text, re.DOTALL | re.IGNORECASE)

    if match:
        federal_text = match.group(1)
        print(f"federal_text: {federal_text}")

        pattern = re.compile(r'\d+\.\d+')
        numbers = pattern.findall(federal_text)

        print(numbers)

        try:
            cleaned_numbers = [str(float(match)) for match in numbers]
            print(f"cleaned_numbers: {cleaned_numbers}")
            return cleaned_numbers
        except Exception as e:
            print(f"An error occurred: {e}")
            return numbers

    return []

def extract_findings(text):
    """Extract the findings text from 'SECTION I - SUMMARY OF AUDITOR'S RESULTS' to 'SECTION II'."""
    pattern = r"Dollar threshold\s*(.*)"
    match = re.search(pattern, text, re.DOTALL | re.IGNORECASE)
    if match:
        findings_text = match.group(1)
        # print(findings_text)
        return findings_text
    return ""

def format_response(response):
    """Format the response."""
    try:
        if isinstance(response, dict):
            return json.dumps(response, indent=4)
        if isinstance(response, str):
            if response.startswith("```json"):
                response = response[7:]
            if response.endswith("```"):
                response = response[:-3]
            response = response.strip()
            return json.loads(response)
    except Exception as e:
        print(f"An error occurred: {e}")
        return response

def create_llm(text, findings_text):
    """Create the LLM model and get responses."""
    chatbot = initialize_huggingface()

    result = []

    response1 = get_huggingface_response(chatbot, f"{prompt}\nContext: {text}\nQuestion: {question_1}", 1)
    response1 = format_response(response1)
    print("Question 1: ", question_1)
    logger.info(f"Question 1:  {question_1}")
    print(response1)
    logger.info(f"response1 : {response1}")
    if response1["answer"] == "Yes" or response1["answer"] == "Unmodified":
        result.append("Yes")
    else:
        result.append("No")



    response2 = get_huggingface_response(chatbot, f"{prompt}\nContext: {text}\nQuestion: {question_2}", 2)
    response2 = format_response(response2)
    print("Question 2: ", question_2)
    print(response2)
    if response2["answer"] == "No" or response2["answer"] == "None":
        result.append("Yes")
    else:
        result.append("No")

    response3 = get_huggingface_response(chatbot, f"{prompt}\nContext: {text}\nQuestion: {question_3}", 3)
    response3 = format_response(response3)
    print("Question 3: ", question_3)
    print(response3)
    if response3["answer"] == "No" or response3["answer"] == "None":
        result.append("Yes")
    else:
        result.append("No")

    response4 = get_huggingface_response(chatbot, f"{prompt}\nContext: {text}\nQuestion: {question_4}", 4)
    response4 = format_response(response4)
    print("Question 4: ", question_4)
    print(response4)
    if response4["answer"] == "No" or response4["answer"] == "None":
        result.append("Yes")
    else:
        result.append("No")

    response5 = get_huggingface_response(chatbot, f"{prompt}\nContext: {text}\nQuestion: {question_5}", 5)
    response5 = format_response(response5)
    print("Question 5: ", question_5)
    print(response5)
    if response5["answer"] == "No" or response5["answer"] == "Unmodified":
        result.append("Yes")
    else:
        result.append("No")

    response6 = get_huggingface_response(chatbot, f"{prompt}\nContext: {findings_text}\nQuestion: {question6}", 6)
    response6 = format_response(response6)
    print("Question 6: ", question6)
    print(response6)
    if response6["answer"] == "No" or response6["answer"] == "None":
        result.append("Yes")
    else:
        result.append("No")

    return result

def create_llm_high_risk(file, aln_numbers):
    """Create the LLM model for high-risk ALN checks."""
    try:
        findings_text = process_sefa(file)
        chatbot = initialize_huggingface()

        result = []

        for aln_number in aln_numbers:
            question1 = f"Are there any 'Material Weakness' identified under the section 'FEDERAL AWARD FINDINGS AND QUESTIONED COSTS' for the ALN number: {aln_number}? Do not consider Significant Deficiencies. Only specify for this ALN number"
            question_2 = f"Are there any 'Modified Opinions' for the ALN number: {aln_number} under the section 'FEDERAL AWARD FINDINGS AND QUESTIONED COSTS'? Only specify for this ALN number"
            question_3 = f"Are there known or likely questioned costs for the ALN number: {aln_number} that exceed '5%' of the total federal awards expended during the audit period? Only specify for this ALN number"

            for question in [question1, question_2, question_3]:
                response = get_huggingface_response(chatbot, f"{prompt_risk}\nContext: {findings_text}\nQuestion: {question}")
                response = format_response(response)
                print("Question : ", question)
                print(response)
                if response["answer"] == "Yes":
                    result.append(aln_number)
                    break

        return result
    except Exception as e:
        return (f"Mistral API Error: {e}")

def process(file):
    """Process the PDF file."""
    try:
        text = extract_text_from_pdf(file)
        section_text = extract_section(text)
        findings_text = extract_findings(text)
        result = create_llm(section_text, findings_text)
        print(result)
        return result
    except Exception as e:
        print(f"An error occurred: {e}")
        return None

def major_programs(file):
    """Process the PDF file for major programs."""
    try:
        text = extract_text_from_pdf(file)
        federal_text = extract_federal_numbers(text)
        return federal_text
    except Exception as e:
        print(f"An error occurred: {e}")
        return None

def process_sefa(file):
    """Process the SEFA PDF file."""
    try:
        text = extract_text_from_pdf(file)
        findings_text = extract_findings(text)
        return findings_text
    except Exception as e:
        print(f"An error occurred: {e}")
        return None