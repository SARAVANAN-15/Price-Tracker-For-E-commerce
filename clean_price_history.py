import csv

INPUT_FILE = 'price_history.csv'
OUTPUT_FILE = 'price_history.csv'

valid_rows = []
removed = 0

with open(INPUT_FILE, 'r', newline='') as infile:
    reader = csv.reader(infile)
    for row in reader:
        if len(row) == 3:
            valid_rows.append(row)
        else:
            removed += 1

with open(OUTPUT_FILE, 'w', newline='') as outfile:
    writer = csv.writer(outfile)
    writer.writerows(valid_rows)

print(f"Kept {len(valid_rows)} valid rows. Removed {removed} malformed rows.") 