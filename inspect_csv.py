import pandas as pd

path = r'C:\Users\yarkady47-s\Downloads\EURUSD_i_M1_200001030015_202603031236.csv'

# Пробуем разные разделители
for sep in ['\t', ',', ';']:
    try:
        df = pd.read_csv(path, sep=sep, nrows=3)
        if len(df.columns) > 1:
            print(f"Separator: '{sep}'")
            print(df.dtypes)
            print(df.head(3))
            break
    except Exception as e:
        print(f"sep={sep}: {e}")

# Считаем строки
df_full = pd.read_csv(path, sep=sep)
print(f"\nTotal rows: {len(df_full):,}")
print(f"Date range: {df_full.iloc[0, 0]} — {df_full.iloc[-1, 0]}")
