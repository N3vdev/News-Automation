import os
import psycopg2
from dotenv import load_dotenv

load_dotenv() 

def get_db_connection():
    return psycopg2.connect(
        host=os.environ["DB_HOST"],
        database=os.environ["DB_NAME"],
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        port=int(os.environ.get("DB_PORT", 5432)),
        sslmode="require"
    )

def insert_project(row_dict: dict, log=None):
    """
    Takes the exact row_dict built by build_row() in Scraper.py
    and inserts it into Supabase. Skips if project_id already exists.
    """
    try:
        conn = get_db_connection()
        cursor = conn.cursor()

        # Skip duplicates by article_url
        cursor.execute(
            "SELECT id FROM green_hydrogen_projects WHERE article_url = %s",
            (row_dict.get("Article URL"),)
        )
        if cursor.fetchone():
            if log:
                log.info(f"  │  [DB] Already exists in DB — skipping")
            cursor.close()
            conn.close()
            return

        cursor.execute("""
            INSERT INTO green_hydrogen_projects (
                project_id, project_name, project_website, company,
                partners, partners_source, country, region,
                location, location_source, latitude, longitude,
                type, total_project_cost_usd_million, total_project_cost_source,
                project_status, announcement, commercial_operation_year,
                commercial_operation_year_source, production_technology,
                production_technology_source, electrolyzer_capacity_mw,
                electrolyzer_capacity_source, power_feedstock, power_feedstock_source,
                reported_green_hydrogen_capacity_mtpa, reported_green_hydrogen_capacity_source,
                final_product, final_product_source, final_product_capacity,
                units, final_product_capacity_source, technology_vendor,
                technology_vendor_source, offtaker, offtaker_source,
                comments, article_url, last_updated
            ) VALUES (
                %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                %s,%s,%s,%s,%s,%s,%s,%s,%s
            )
        """, (
            row_dict.get("Project ID"),
            row_dict.get("Project Name"),
            row_dict.get("Project Website"),
            row_dict.get("Company"),
            row_dict.get("Partners"),
            row_dict.get("Partners Source"),
            row_dict.get("Country"),
            row_dict.get("Region"),
            row_dict.get("Location"),
            row_dict.get("Location Source"),
            row_dict.get("Latitude"),
            row_dict.get("Longitude"),
            row_dict.get("Type"),
            row_dict.get("Total Project Cost (USD Million)"),
            row_dict.get("Total Project Cost Source"),
            row_dict.get("Project Status"),
            row_dict.get("Announcement"),
            int(row_dict["Commercial Operation Year"]) if row_dict.get("Commercial Operation Year") else None,
            row_dict.get("Commercial Operation Year Source"),
            row_dict.get("Production Technology"),
            row_dict.get("Production Technology Source"),
            row_dict.get("Electrolyzer Capacity in Megawatt (MW)"),
            row_dict.get("Electrolyzer Capacity Source"),
            row_dict.get("Power Feedstock"),
            row_dict.get("Power Feedstock Source"),
            row_dict.get("Reported Green Hydrogen Capacity in Million Tonnes Per Annum (Mtpa)"),
            row_dict.get("Reported Green Hydrogen Capacity Source"),
            row_dict.get("Final Product"),
            row_dict.get("Final Product Source"),
            row_dict.get("Final Product Capacity"),
            row_dict.get("Units"),
            row_dict.get("Final Product Capacity Source"),
            row_dict.get("Technology Vendor"),
            row_dict.get("Technology Vendor Source"),
            row_dict.get("Offtaker"),
            row_dict.get("Offtaker Source"),
            row_dict.get("Comments"),
            row_dict.get("Article URL"),
            row_dict.get("Last Updated"),
        ))

        conn.commit()
        cursor.close()
        conn.close()

        if log:
            log.info(f"  │  [DB] ✓ Inserted into Supabase")

    except Exception as e:
        if log:
            log.error(f"  │  [DB] ✗ Insert failed: {e}")