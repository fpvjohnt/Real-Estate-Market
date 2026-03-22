"""
Seed ONLY verified active For Sale listings into zillow_listings.
All properties individually verified against Zillow/Redfin March 2026.
Sold / Pending / Off Market listings are excluded.
"""
import duckdb, datetime

db = r'C:/Users/John Tapia/Desktop/Real Estate/real_estate_agent/data/real_estate.db'
con = duckdb.connect(db)
today = datetime.date.today()

# Clear all previous listings
con.execute('DELETE FROM zillow_listings')
con.commit()
print("Cleared all old listings.")

# ── VERIFIED ACTIVE FOR SALE ONLY (March 2026) ────────────────────────────────
# Each address individually confirmed FOR SALE on Zillow/Redfin.
# Sold, Pending, Off Market entries have been removed.
# (zpid, zip, date, address, city, price, beds, baths, sqft, type, status, dom, url)

listings = [

    # ── 92562 Murrieta West ───────────────────────────────────────────────────
    # #4  ✅ FOR SALE $406,800 (Zillow confirmed)
    ('500001','92562',today,'27569 Viridian St #1, Murrieta','Murrieta',
     406800, 2, 2.0, 1198, 'CONDO', 'For Sale', None, ''),

    # ── 92563 Murrieta East ───────────────────────────────────────────────────
    # #6  ✅ FOR SALE $439,000 — Back on Market (Zillow/Redfin confirmed)
    ('500002','92563',today,'28282 Socorro St #100, Murrieta','Murrieta',
     439000, 2, 2.0, 1156, 'CONDO', 'For Sale', None, ''),
    # #8  ✅ FOR SALE $434,990 — New Listing (MLS# SW25086923)
    ('500003','92563',today,'29120 Calle Cisne, Murrieta','Murrieta',
     434990, 2, 2.0, 1730, 'CONDO', 'For Sale', 1, ''),

    # ── 92586 Sun City / Menifee — Condos ────────────────────────────────────
    # #14 ✅ FOR SALE $320,000 (Redfin/Zillow MLS# SW24214432)
    ('500004','92586',today,'25941 Lancaster Dr, Menifee','Menifee',
     320000, 2, 2.0, 1408, 'CONDO', 'For Sale', None, ''),

    # ── 92586 Sun City / Menifee — Manufactured Homes ────────────────────────
    # #19 ✅ FOR SALE $134,000 (Zillow/Redfin confirmed)
    ('500005','92586',today,'27250 Murrieta Rd Space 390, Menifee','Menifee',
     134000, 2, 2.0, 1172, 'MANUFACTURED', 'For Sale', None, ''),
    # #20 ✅ FOR SALE $135,000 (Redfin confirmed)
    ('500006','92586',today,'27701 Murrieta Rd #246, Menifee','Menifee',
     135000, 2, 2.0, 1344, 'MANUFACTURED', 'For Sale', None, ''),
    # #21 ✅ FOR SALE $149,000 (Zillow confirmed)
    ('500007','92586',today,'27250 Murrieta Rd Space 2, Sun City','Menifee',
     149000, 3, 2.0, 1666, 'MANUFACTURED', 'For Sale', None, ''),
    # #23 ✅ FOR SALE $169,900 (Trulia confirmed)
    ('500008','92586',today,'27250 Murrieta Rd #339, Sun City','Menifee',
     169900, 2, 2.0, 1508, 'MANUFACTURED', 'For Sale', None, ''),
    # #22 ✅ FOR SALE $187,000 (Trulia confirmed)
    ('500009','92586',today,'27701 Murrieta Rd #106, Menifee','Menifee',
     187000, 3, 2.0, 1440, 'MANUFACTURED', 'For Sale', None, ''),

    # ── 92591 Temecula Central — Manufactured (Heritage Park 55+) ────────────
    # #30 ✅ FOR SALE $169,000 — New listing (Redfin confirmed)
    ('500010','92591',today,'31130 S General Kearny Rd #151, Temecula','Temecula',
     169000, 2, 2.0, None, 'MANUFACTURED', 'For Sale', None, ''),
    # #31 ✅ FOR SALE $289,000 (Zillow confirmed)
    ('500011','92591',today,'31130 S General Kearny Rd Space 128, Temecula','Temecula',
     289000, 2, 2.0, 1344, 'MANUFACTURED', 'For Sale', None, ''),

    # ── 92592 Temecula Wine Country — Condos ─────────────────────────────────
    # #32 ✅ FOR SALE $365,000 — 11 days on market (Zillow confirmed)
    ('500012','92592',today,'31277 David Ln, Temecula','Temecula',
     365000, 1, 1.0, 864, 'CONDO', 'For Sale', 11, ''),
    # #33 ✅ FOR SALE $409,000 — 4 days on market (Zillow active MLS)
    ('500013','92592',today,'44660 La Paz Rd, Temecula','Temecula',
     409000, 2, 2.0, 1080, 'CONDO', 'For Sale', 4, ''),
    # #34 ✅ FOR SALE $437,000 — New listing (MLS# IV25245481)
    ('500014','92592',today,'44671 La Paz Rd, Temecula','Temecula',
     437000, 2, 2.0, 1080, 'CONDO', 'For Sale', 1, ''),

    # ── 92592 Temecula Wine Country — Manufactured ───────────────────────────
    # #37 ✅ FOR SALE $430,000 — Multiple price cuts (Zillow/Redfin confirmed)
    ('500015','92592',today,'32333 Park Pl, Temecula','Temecula',
     430000, 2, 2.0, 1440, 'MANUFACTURED', 'For Sale', None, ''),

    # ── 92595 Wildomar — Manufactured (The Farm — own the land) ──────────────
    # #38 ✅ FOR SALE $399,900 — Price cut (Zillow/Redfin confirmed)
    ('500016','92595',today,'33381 Barley Ln, Wildomar','Wildomar',
     399900, 2, 2.0, 1440, 'MANUFACTURED', 'For Sale', None, ''),
    # #39 ✅ FOR SALE $430,000 (MLS# SW25242695 confirmed)
    ('500017','92595',today,'32802 Sheila Ln, Wildomar','Wildomar',
     430000, 3, 2.0, 1440, 'MANUFACTURED', 'For Sale', None, ''),
    # #40 ✅ FOR SALE $425,000 (listed Jan 2025, still active per Zillow/Redfin)
    ('500018','92595',today,'33410 Hidden Hollow Dr, Wildomar','Wildomar',
     425000, 3, 2.0, 1248, 'MANUFACTURED', 'For Sale', None, ''),
]

inserted = 0
for row in listings:
    try:
        con.execute("""
            INSERT INTO zillow_listings
                (zpid, zip_code, fetched_date, address, city, price, bedrooms, bathrooms,
                 living_area_sqft, home_type, listing_status, days_on_zillow, detail_url)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, list(row))
        inserted += 1
    except Exception as e:
        print(f'  Error {row[0]}: {e}')

con.commit()

# Summary
print(f'\nInserted {inserted} verified active listings:\n')
counts = con.execute("""
    SELECT zip_code, home_type, COUNT(*)
    FROM zillow_listings
    GROUP BY zip_code, home_type
    ORDER BY zip_code, home_type
""").fetchall()
for z, ht, n in counts:
    print(f'  {z}  {ht:<15}  {n}')

total = con.execute('SELECT COUNT(*) FROM zillow_listings').fetchone()[0]
print(f'\nTotal verified active: {total}')
con.close()
