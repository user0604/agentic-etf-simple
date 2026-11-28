import json
with open('data/articles/new_urls_to_save.json') as f:
    urls = json.load(f)
print(f'Total URLs: {len(urls)}')

for sid, folder in [('4056','premium'),('4299','epic'),('4860','stock-advisor'),('18','rankings'),('4198','stock-advisor')]:
    p = '/premium/' + sid + '/'
    count = sum(1 for u in urls if p in u)
    print(f'{folder} (/{sid}/): {count}')

# Also show some samples
print("\nSample URLs by service:")
for sid, folder in [('4056','premium'),('4299','epic'),('18','rankings')]:
    p = '/premium/' + sid + '/'
    sample = [u for u in urls if p in u][:3]
    print(f"\n{folder} ({len(sample)} samples):")
    for s in sample:
        print(f"  {s}")