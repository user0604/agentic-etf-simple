#!/usr/bin/env python3
"""
Save Motley Fool premium articles from JSON URL list to .md files.
Processes the CDP-connected browser to extract article content.
"""
import json
import os
import re
import sys
import time
from urllib.parse import urlparse

BASE_DIR = "D:/Dev/Claude/20260601_BuyRecommender/data/articles"

# Folder mapping by service ID in URL
SERVICE_MAP = {
    '4056': ('premium', 'premium'),
    '4299': ('epic', 'epic'),
    '4860': ('stock-advisor', 'stock-advisor'),
    '18': ('rankings', 'hidden-gems'),
    '4198': ('stock-advisor', 'stock-advisor'),
}

def slugify(title):
    """Convert title to URL-friendly slug."""
    slug = title.lower()
    # Replace any non-alphanumeric character (except hyphens) with hyphens
    slug = re.sub(r'[^a-z0-9]+', '-', slug)
    # Remove leading/trailing hyphens
    slug = slug.strip('-')
    return slug

def extract_date_from_url(url):
    """Extract YYYY-MM-DD date from URL path."""
    # Try /2026/06/15/ pattern first
    m = re.search(r'/(\d{4})/(\d{2})/(\d{2})/', url)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    # For stocks/ path, check coverage/2026/06/12 pattern
    m = re.search(r'/coverage/(\d{4})/(\d{2})/(\d{2})/', url)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return None

def get_folder_and_service(url):
    """Determine the folder and service name from URL."""
    for sid, (folder, service) in SERVICE_MAP.items():
        if f'/premium/{sid}/' in url:
            return folder, service
    return 'premium', 'premium'

def save_article(url, article_data):
    """Save article as .md file with YAML frontmatter."""
    title = article_data.get('title', 'Untitled')
    subtitle = article_data.get('subtitle', '')
    content = article_data.get('content', '')
    
    if not title and not content:
        return None, "Empty article (no title or content)"
    
    date_str = extract_date_from_url(url)
    if not date_str:
        return None, f"Could not extract date from URL: {url}"
    
    slug = slugify(title if title else url.rstrip('/').split('/')[-1])
    folder, service = get_folder_and_service(url)
    
    filename = f"{date_str}-{slug}.md"
    filepath = os.path.join(BASE_DIR, folder, filename)
    
    # Build article body with subtitle
    article_body = ""
    if subtitle:
        article_body = f"**{subtitle}**\n\n"
    article_body += content
    
    frontmatter = f"""---
title: "{title}"
url: "{url}"
date: "{date_str}"
service: "{service}"
---

{article_body}
"""
    
    os.makedirs(os.path.dirname(filepath), exist_ok=True)
    with open(filepath, 'w', encoding='utf-8') as f:
        f.write(frontmatter)
    
    return filepath, None

def extract_article_js():
    """JavaScript to extract article content from the page."""
    return """
    JSON.stringify({
      title: (document.querySelector('h1')?.textContent?.trim() || ''),
      subtitle: (document.querySelector('.article-subtitle, h2')?.textContent?.trim() || document.querySelector('p strong')?.textContent?.trim() || ''),
      content: Array.from(document.querySelectorAll('article p, article h2, article h3, article h4, article li'))
        .map(el => el.textContent.trim()).filter(t => t.length > 0).join('\\n\\n')
    });
    """

def main():
    # Load URLs
    with open(os.path.join(BASE_DIR, 'new_urls_to_save.json')) as f:
        urls_raw = json.load(f)
    
    # If passed batch indices, use those
    if len(sys.argv) > 1:
        batch_start = int(sys.argv[1])
        batch_end = int(sys.argv[2]) if len(sys.argv) > 2 else batch_start + 20
        urls = urls_raw[batch_start:batch_end]
        batch_label = f"[{batch_start}-{batch_end}]"
    else:
        urls = urls_raw
        batch_label = "[all]"
    
    print(f"Batch {batch_label}: Processing {len(urls)} articles")
    
    # Check for CDP connection by navigating to first URL
    # The agent will handle CDP navigation via its tools
    results = []
    
    for i, url in enumerate(urls):
        print(f"\n--- Article {i+1}/{len(urls)} ---")
        print(f"URL: {url}")
        
        folder, service = get_folder_and_service(url)
        date = extract_date_from_url(url)
        print(f"Folder: {folder}, Service: {service}, Date: {date}")
        
        # Extract slug from URL for the filename
        url_path = urlparse(url).path.rstrip('/')
        path_parts = url_path.split('/')
        # Get the last meaningful segment
        slug_candidate = path_parts[-1] if path_parts else "article"
        
        results.append({
            'url': url,
            'folder': folder,
            'service': service,
            'date': date,
            'slug_candidate': slug_candidate,
            'status': 'pending'
        })
    
    # Output results as JSON for the agent to process
    print("\n\n=== BATCH_SUMMARY ===")
    print(json.dumps(results, indent=2))

if __name__ == '__main__':
    main()