from domain.shift_seed import seed_shift_batch
from domain.training import examples


def seed(conn):
    conn.execute(
        """INSERT INTO painted_spans (code,setting,fabric_g,flat_limit_mm)
           VALUES ('SPAN-C11','Backyard scale paint model',115,24) ON CONFLICT (code) DO NOTHING""",
    )
    with conn.cursor() as cursor:
        cursor.executemany(
            """INSERT INTO sag_examples(ref,span_cm,fabric_g,droop_mm) VALUES (%s,%s,%s,%s)
               ON CONFLICT (ref) DO NOTHING""", list(examples()),
        )
    seed_shift_batch(conn)
