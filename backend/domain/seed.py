from domain.demo import JUDGES, history


def seed(conn):
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO gallery_faces(code,surface,label) VALUES (%s,%s,%s) ON CONFLICT (code) DO NOTHING",
            [("FACE-LAM-07","laminate","白色覆膜说明牌"),("FACE-MAT-06","matte","消光展柜展签"),
             ("FACE-COAT-04","coated","灰框涂层展签")],
        )
        cursor.executemany(
            "INSERT INTO scoring_panels(code,bench_label) VALUES (%s,%s) ON CONFLICT (code) DO NOTHING",
            [(code, f"盲评工位 {index+1}") for index, code in enumerate(JUDGES)],
        )
        cursor.executemany(
            "INSERT INTO wipe_calibration(reference,surface,medium,passes,judge,ordinal) VALUES (%s,%s,%s,%s,%s,%s) "
            "ON CONFLICT (reference) DO NOTHING", history(),
        )
