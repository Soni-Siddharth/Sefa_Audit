from huggingface_hub import InferenceClient
from transformers import AutoModelForCausalLM, pipeline, AutoTokenizer
from dotenv import load_dotenv, find_dotenv
import os
import pandas as pd
import re
from mistralai import Mistral
import io
import json
import time
import numpy as np
import requests
from io import BytesIO
from huggingface_hub import login
from ui.ui import SEFAProcessor
import logging
from RiskQA.functions import process, major_programs, get_compliance_db, get_high_riskALN, create_llm_high_risk
from RiskQA.typeAB import amount_to_be_tested, threshold_for_type, identify_typeA_typeB, process_df, typeA_list, typeB_list
from RiskQA.high_risk_type_b import func
from RiskQA.constants import QA
from RiskQA.due_date_check import due_date_process
import subprocess
from langchain_openai import ChatOpenAI
from langchain_core.messages import HumanMessage
import torch
import tempfile
from strategies.Group_Map import Group_and_map
from strategies.cal_bb import CAL_BB