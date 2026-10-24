from pathlib import Path
import shutil

file = Path("app/templates/admin/catalog.html")
text = file.read_text()

marker = "{% set ps = c.products | selectattr('name') | list %}"
if marker not in text:
    raise SystemExit("ERROR: Product table marker nahi mila. File unchanged.")

start = text.index(marker)
loop_end = text.index("{% endfor %}\n{% endblock %}", start)
outer_div = text.rfind("</div>", start, loop_end)

if outer_div == -1:
    raise SystemExit("ERROR: Category closing div nahi mila. File unchanged.")

replacement = """
{% set ps = c.products | selectattr('name') | list %}
{% if ps %}
<div class="opus-product-grid">
{% for p in ps if (not q or q in p.name.lower()) %}
<article class="opus-product-card {{ 'opus-inactive' if not p.is_active }}">
  <a class="opus-product-image" href="{{ url_for('admin.product', pid=p.id) }}">
    {% if p.image_filename %}
      <img src="{{ url_for('static', filename='uploads/products/' ~ p.image_filename) }}"
           alt="{{ p.name }}" loading="lazy">
    {% else %}
      <div class="opus-image-placeholder">
        <i class="bi bi-image"></i>
        <span>Product Image</span>
      </div>
    {% endif %}
  </a>

  <div class="opus-product-info">
    <div class="opus-product-heading">
      <h3>{{ p.name }}</h3>
      {% if not p.is_active %}<span class="pill man">Inactive</span>{% endif %}
    </div>

    {% if p.group %}
      <div class="opus-product-group">{{ p.group.name }}</div>
    {% endif %}

    <div class="opus-pack-label">Available Can Sizes</div>
    {% set pack_ns = namespace(names=[]) %}
    {% for b in p.base_codes if b.is_active %}
      {% for v in b.variants if v.is_active and v.pack_size and v.pack_size.is_active %}
        {% if v.pack_size.display_name not in pack_ns.names %}
          {% set pack_ns.names = pack_ns.names + [v.pack_size.display_name] %}
        {% endif %}
      {% endfor %}
    {% endfor %}

    <div class="opus-pack-list">
      {% for size in pack_ns.names %}
        <span class="opus-pack-chip">{{ size }}</span>
      {% else %}
        <span class="opus-no-packs">Sizes not configured</span>
      {% endfor %}
    </div>

    <a class="btn btn-outline-primary btn-sm opus-manage"
       href="{{ url_for('admin.product', pid=p.id) }}">
       <i class="bi bi-pencil-square"></i> Manage Product
    </a>
  </div>
</article>
{% endfor %}
</div>
{% else %}
{{ empty('palette', 'No products in ' ~ c.name ~ ' yet') }}
{% endif %}
"""

css = """
<style>
.opus-product-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 16px;
  margin: 16px 0 8px;
}
.opus-product-card {
  min-width: 0;
  overflow: hidden;
  border: 1px solid #e2e8f0;
  border-radius: 14px;
  background: #fff;
  box-shadow: 0 3px 12px rgba(15, 23, 42, .06);
  transition: transform .18s ease, box-shadow .18s ease;
}
.opus-product-card:hover {
  transform: translateY(-3px);
  box-shadow: 0 8px 22px rgba(15, 23, 42, .11);
}
.opus-product-image {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 190px;
  padding: 12px;
  background: #f8fafc;
  text-decoration: none;
}
.opus-product-image img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: contain;
}
.opus-image-placeholder {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  color: #94a3b8;
}
.opus-image-placeholder i { font-size: 42px; }
.opus-image-placeholder span { font-size: 12px; }
.opus-product-info { padding: 14px; }
.opus-product-heading {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px;
}
.opus-product-heading h3 {
  margin: 0;
  font-size: 17px;
  font-weight: 700;
  overflow-wrap: anywhere;
}
.opus-product-group {
  margin-top: 6px;
  color: #64748b;
  font-size: 13px;
}
.opus-pack-label {
  margin-top: 14px;
  margin-bottom: 8px;
  color: #64748b;
  font-size: 12px;
  font-weight: 600;
}
.opus-pack-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  min-height: 28px;
}
.opus-pack-chip {
  display: inline-flex;
  align-items: center;
  padding: 5px 9px;
  border: 1px solid #bfdbfe;
  border-radius: 7px;
  background: #eff6ff;
  color: #1d4ed8;
  font-size: 12px;
  font-weight: 700;
}
.opus-no-packs { color: #94a3b8; font-size: 12px; }
.opus-manage { width: 100%; margin-top: 14px; }
.opus-inactive { opacity: .7; }
@media (max-width: 1100px) {
  .opus-product-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
@media (max-width: 700px) {
  .opus-product-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
  .opus-product-image { height: 145px; padding: 8px; }
  .opus-product-info { padding: 10px; }
  .opus-product-heading h3 { font-size: 15px; }
  .opus-pack-chip { padding: 4px 7px; font-size: 11px; }
  .opus-manage { font-size: 12px; }
}
@media (max-width: 360px) {
  .opus-product-grid { grid-template-columns: 1fr; }
  .opus-product-image { height: 190px; }
}
</style>
"""

updated = text[:start] + replacement + text[outer_div:]
if "{% block body %}" not in updated:
    raise SystemExit("ERROR: Body block nahi mila. File unchanged.")

if "opus-product-grid" not in updated:
    raise SystemExit("ERROR: Card layout verify nahi hua. File unchanged.")

if "<style>" not in updated:
    updated = updated.replace("{% block body %}", "{% block body %}\n" + css, 1)

backup = Path("app/templates/admin/catalog_before_cards.bak")
shutil.copy2(file, backup)
file.write_text(updated)

print("SUCCESS: Product cards layout applied.")
print("Backup saved:", backup)
print("Template:", file)
