import pandas as pd
import json

# if high risk then 40% min else 20% min
def amount_to_be_tested(risk_type,total_federal_exp):
  if risk_type == 'High':
    return total_federal_exp * 0.4
  else:
    return total_federal_exp * 0.2
  



# threshold for type A and type B from table
def threshold_for_type(total_federal_exp):
  print(total_federal_exp, 25e6)
  if total_federal_exp >= 750000 and total_federal_exp <= 25e6:
    print(750000)
    return 750000
  elif total_federal_exp > 25e6 and total_federal_exp <= 100e6:
    print(total_federal_exp * 0.03)
    return total_federal_exp * 0.03
  elif total_federal_exp > 100e6 and total_federal_exp <= 1e9:
    return 3e6
  elif total_federal_exp > 1e9 and total_federal_exp <= 10e9:
    return total_federal_exp * 0.003
  elif total_federal_exp > 10e9 and total_federal_exp <= 20e9:
    return 30e6
  elif total_federal_exp > 20e9:
    return total_federal_exp * 0.0015
  


# identify type A or type B
def identify_typeA_typeB( exp_total, threshold):
  if exp_total > threshold:
    print(True)
    return 'A'
  else:
    return 'B'
  
  
def process_df(df):
  print(df.columns)
  new_df = df[['CFDA', 'EXPENDITURES']]
  new_df['EXPENDITURES'] = pd.to_numeric(new_df['EXPENDITURES'], errors='coerce')
  new_df = new_df[new_df['CFDA'] != 'NONFED']
  new_df = new_df.groupby('CFDA', as_index=False).agg({'EXPENDITURES': 'sum'})
  print(f"Expenditures column types: {new_df['EXPENDITURES'].apply(type).unique()}")
  new_df = new_df[new_df['EXPENDITURES'] > 0]
  new_df = new_df[new_df['EXPENDITURES'].notna()]
  # Count null values (NaN, None)
  null_count = df['EXPENDITURES'].isna().sum()
  
  # Count empty strings ("")
  empty_string_count = (new_df['EXPENDITURES'] == "").sum()
  
  
  # Total count of all empty/null values
  total_empty = int(null_count) + int(empty_string_count)
  
  print(f"Null values (NaN/None): {null_count}")
  print(f"Empty strings (\"\"): {empty_string_count}")
  print(f"Total empty/null values: {total_empty}")
  new_df = new_df.reset_index(drop=True)
  total_federal_exp = new_df['EXPENDITURES'].sum()
  print(total_federal_exp)
  return new_df, total_federal_exp
 


def typeA_list(df):
  print(df[df['Type A or B'] == 'A'])
  print("from typeA_list")
  return df[df['Type A or B'] == 'A']



def typeB_list(df):
  print(df[df['Type A or B'] == 'B'])
  print("from typeB_list")
  return df[df['Type A or B'] == 'B']






