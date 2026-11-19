
import os
import dotenv
import requests
from datetime import datetime, timedelta
import logging
from dateutil.relativedelta import relativedelta
 
# Logging configuration
log_dir = "./"
log_file = os.path.join(log_dir, "audit_logs.log")
if not os.path.exists(log_dir):
    os.makedirs(log_dir)
logger = logging.getLogger("SEFAAudit")
logger.setLevel(logging.INFO)
fh = logging.FileHandler(log_file, mode='a')
fh.setFormatter(logging.Formatter('%(asctime)s - %(levelname)s - %(message)s'))
logger.addHandler(fh)
logger.info("Logging initialized. Starting application.")
 
# def fetch_data(auditee_name):
#     """Fetch data from FAC API"""
#     dotenv.load_dotenv()
#     api_key = os.getenv('fac_gov')
#     url = f'https://api.fac.gov/general?auditee_name=ilike.{auditee_name}'
#     headers = {
#         'accept-profile': 'api_v1_1_0',
#         'x-api-key': api_key,
#         'content-type': 'application/json'
#     }
#     response = requests.get(url, headers=headers)
#     if response.status_code == 200:
#         return response.json()
#     else:
#         print(f'Error: {response.status_code}')
#         return None
 
 
def fetch_data(auditee_name=None, auditee_uei=None, year1=None, year2=None):
    """
    Fetch data from FAC API using auditee_name first.
    If data for both years is not found, fallback to using auditee_uei (if provided).
    """
    dotenv.load_dotenv()
    api_key = os.getenv('fac_gov')
    headers = {
        'accept-profile': 'api_v1_1_0',
        'x-api-key': api_key,
        'content-type': 'application/json'
    }
 
    # def has_years(data, y1, y2):
    #     found_years = {item['audit_year'] for item in data}
    #     print(f"Found years in data: {found_years}")
    #     print(f"Type of years: {type(y1)}, {type(y2)}")
    #     if y1 in found_years:
    #         print(f"Year {y1} found in data.")
    #     if y2 in found_years:
    #         print(f"Year {y2} found in data.")
    #     if y1 in found_years and y2 in found_years:
    #         logger.info(f"Both years {y1} and {y2} found in data: {found_years}")
    #         return True
    #     else:
    #         logger.warning(f"Years {y1} or {y2} not found in data: {found_years}")
    #         return False
 
    def has_years(data, y1, y2):
        found_years = {item['audit_year'] for item in data}
        print(f"Found years in data: {found_years}")
        return y1 in found_years and y2 in found_years
 
    # using auditee_name to fetch data
    if auditee_name:
        url = f"https://api.fac.gov/general?auditee_name=ilike.{auditee_name}"
        response = requests.get(url, headers=headers)
        if response.status_code == 200:
            data = response.json()
            if has_years(data, year1, year2):
                logger.info(f"Data for both years found using auditee_name: {auditee_name}")
                print(f"Data for both years found using auditee_name: {auditee_name}")
                return data
            else:
                logger.warning(f"Missing year data using auditee_name. Trying auditee_uei fallback if provided.")
                print(f"Missing year data using auditee_name: {auditee_name}. Trying auditee_uei fallback if provided.")
                # if data not found for both years, using auditee_uei if provided
                if auditee_uei:
                    url = f"https://api.fac.gov/general?auditee_uei=eq.{auditee_uei}"
                    response = requests.get(url, headers=headers)
                    if response.status_code == 200:
                        data = response.json()
                        print(f"Data fetched using auditee_uei: {auditee_uei}")
                        print(f"data: {data}")
                        if has_years(data, year1, year2):
                            print(f"Data for both years found using auditee_uei: {auditee_uei}")
                            logger.info(f"Data for both years found using auditee_uei: {auditee_uei}")
                            return data
                        else:
                            logger.error(f"Even using auditee_uei, one or both years not found.")
                            return data
                    else:
                        print(f"Failed to fetch using auditee_uei. Status code: {response.status_code}")
                        logger.error(f"Failed to fetch using auditee_uei. Status code: {response.status_code}")
 
   
 
    return None
 
 
def get_two_years_data(data, year1, year2):
    """Get data for two years"""
    print("-------------")
    print([finding for finding in data if finding['audit_year'] in [year1, year2]])
    return [finding for finding in data if finding['audit_year'] in [year1, year2]]
 
def get_fiscal_year(data):
    """Get fiscal year end date for two years"""
    for findings in data:
        logger.info(f"Audit year: {findings['audit_year']}, FY End Date: {findings['fy_end_date']}")
    # logger.info(f"{{finding['audit_year']: finding['fy_end_date'] for finding in data}}")
    return {finding['audit_year']: finding['fy_end_date'] for finding in data}
 
def due_date(fy_end_date):
    """Calculate due date for submission"""
    fy_end_date = datetime.strptime(fy_end_date, '%Y-%m-%d')
    fy_end_date + relativedelta(months=9)
    # fy_end_date + timedelta(days=9*30.44)
    logger.info(f"{(fy_end_date + relativedelta(months=9)).strftime('%Y-%m-%d')}")
    return (fy_end_date + relativedelta(months=9)).strftime('%Y-%m-%d')
 
def check_within_due_date(submitted_date, due_date):
    """Check if submitted date is within due date"""
    submitted_date = datetime.strptime(submitted_date, '%Y-%m-%d')
    due_date = datetime.strptime(due_date, '%Y-%m-%d')
    logger.info(f"submitted_date={submitted_date}")
    logger.info(f"due_date={due_date}")
    logger.info(f"submitted_date <= due_date ={submitted_date <= due_date}")
    print(f"submitted_date <= due_date ={submitted_date <= due_date}")
    return submitted_date <= due_date
 
# def validate(auditee_name, year1, year2):
#     """Validate due date for two years"""
#     data = fetch_data(auditee_name)
#     if not data:
#         return None, None
   
#     try:
#         two_years_data = get_two_years_data(data, year1, year2)
#         fiscal_years = get_fiscal_year(two_years_data)
#         logger.info("YES")
#         due_date1 = due_date(fiscal_years[year1])
#         due_date2 = due_date(fiscal_years[year2])
#         submitted_dates = {finding['audit_year']: finding['submitted_date'] for finding in two_years_data}
#         if due_date1:
#             within_due_date1 = check_within_due_date(submitted_dates[year1], due_date1)
#         if due_date2:
#             within_due_date2 = check_within_due_date(submitted_dates[year2], due_date2)
#         return within_due_date1, within_due_date2
#     except Exception as e:
#         print(f'Error: {e}')
#         return None, None
 
def validate(auditee_name,auditee_uei,year1, year2):
    """Validate due date for two years, returning results even if some steps fail."""
    # Initialize results
    within_due_date1 = None
    within_due_date2 = None
   
    # Fetch data
    data = fetch_data(auditee_name, auditee_uei, year1, year2)
    print("---------")
    # print(f"Fetched data: \n{data}")
    if not data:
        logger.error(f"No data fetched for auditee: {auditee_name}")
        return None, None  # Critical failure, no data to proceed
   
    try:
        # Get data for the two specified years
        two_years_data = get_two_years_data(data, year1, year2)
        if not two_years_data:
            logger.error(f"No data found for years {year1}, {year2}")
            return None, None  # Critical failure, no relevant data
       
        # Get fiscal year end dates
        fiscal_years = get_fiscal_year(two_years_data)
       
        # Get submitted dates
        submitted_dates = {finding['audit_year']: finding['submitted_date'] for finding in two_years_data}
        print(f"submitted_dates: {submitted_dates}")
       
        # Process year1
        if year1 in fiscal_years and year1 in submitted_dates:
            try:
                due_date1 = due_date(fiscal_years[year1])
                if due_date1 and submitted_dates[year1]:
                    within_due_date1 = check_within_due_date(submitted_dates[year1], due_date1)
            except Exception as e:
                logger.error(f"Error processing year {year1}: {e}")
                within_due_date1 = None
        else:
            logger.warning(f"Missing fiscal or submitted date for year {year1}")
       
        # Process year2
        if year2 in fiscal_years and year2 in submitted_dates:
            try:
                due_date2 = due_date(fiscal_years[year2])
                if due_date2 and submitted_dates[year2]:
                    within_due_date2 = check_within_due_date(submitted_dates[year2], due_date2)
            except Exception as e:
                logger.error(f"Error processing year {year2}: {e}")
                within_due_date2 = None
        else:
            logger.warning(f"Missing fiscal or submitted date for year {year2}")
       
        return within_due_date1, within_due_date2
   
    except Exception as e:
        logger.error(f"Unexpected error in validate: {e}")
        return within_due_date1, within_due_date2
 
def get_answers(auditee_name, auditee_uei,year1, year2):
    """Get answers for GAAP, Material Weakness, and Going Concern"""
    data = fetch_data(auditee_name, auditee_uei, year1, year2)
    if not data:
        return None, None, None, None, None, None
   
    two_years_data = get_two_years_data(data, year1, year2)
    gaap, material_weakness, going_concern = [], [], []
   
    for finding in two_years_data:
        gaap.append(finding['gaap_results'])
        material_weakness.append(finding['is_internal_control_material_weakness_disclosed'])
        going_concern.append(finding['is_going_concern_included'])
   
    gaap1 = "Yes" if gaap[0] == "unmodified_opinion" else "No"
    gaap2 = "Yes" if gaap[1] == "unmodified_opinion" else "No"
   
    material_weakness1 = "Yes" if material_weakness[0] == "No" else "No"
    material_weakness2 = "Yes" if material_weakness[1] == "No" else "No"
   
    going_concern1 = "Yes" if going_concern[0] == "No" else "No"
    going_concern2 = "Yes" if going_concern[1] == "No" else "No"
   
    return gaap1, gaap2, material_weakness1, material_weakness2, going_concern1, going_concern2
 
def due_date_process(auditee_name, auditee_uei,one_year_ago, two_years_ago):
    """Process due date check"""
    ans1, ans2 = validate(auditee_name, auditee_uei,one_year_ago, two_years_ago)
    print(ans1)
    print(ans2)
    # if ans1 is None or ans2 is None:
    #     return None, None
    if ans1 is None and ans2 is not None:
        logger.warning(f"Data for {auditee_name} for year {one_year_ago} is not available.")
        return None, ans2
    if ans2 is None and ans1 is not None:
        logger.warning(f"Data for {auditee_name} for year {two_years_ago} is not available.")
        return ans1, None
    return ("Yes" if ans1 else "No"), ("Yes" if ans2 else "No")
 
 
 
## testing
 
if __name__ == "__main__":
    auditee_name = "KIOWA TRIBE"
    auditee_uei = "MDD2VNW1LDR8"
    one_year_ago = "2023"
    two_years_ago = "2022"
    # Example usage
    ans1, ans2 = due_date_process(auditee_name, auditee_uei, one_year_ago, two_years_ago)
    print(ans1)
    print(ans2)
    if ans1 is not None and ans2 is not None:
        print(f"Year {one_year_ago} within due date: {ans1}")
        print(f"Year {two_years_ago} within due date: {ans2}")
    else:
        print("Error in processing due date check.")
    # Example usage for getting answers
    gaap1, gaap2, material_weakness1, material_weakness2, going_concern1, going_concern2 = get_answers(auditee_name, auditee_uei, one_year_ago, two_years_ago)
    print(f"GAAP Year {one_year_ago}: {gaap1}, Year {two_years_ago}: {gaap2}")
    print(f"Material Weakness Year {one_year_ago}: {material_weakness1}, Year {two_years_ago}: {material_weakness2}")
    print(f"Going Concern Year {one_year_ago}: {going_concern1}, Year {two_years_ago}: {going_concern2}")
    # Example usage for fetching data
    data = fetch_data(auditee_name, auditee_uei, one_year_ago, two_years_ago)
    if data:
        print(f"Data fetched for {auditee_name}: {data}")
    else:
        print("No data found for the specified auditee and years.")