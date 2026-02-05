import csv

INPUT_FILE = 'products.csv'
OUTPUT_FILE = 'products.csv'

valid_rows = []
removed = 0

with open(INPUT_FILE, 'r', newline='', encoding='utf-8') as infile:
    reader = csv.reader(infile)
    for row in reader:
        if len(row) == 5:
            valid_rows.append(row)
        else:
            removed += 1

with open(OUTPUT_FILE, 'w', newline='', encoding='utf-8') as outfile:
    writer = csv.writer(outfile)
    writer.writerows(valid_rows)

print(f"Kept {len(valid_rows)} valid rows. Removed {removed} malformed/old rows.") 