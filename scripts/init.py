from loyalty import data, sql_client


def main():
    conn = sql_client.connect()
    data.initialize(conn)


if __name__ == "__main__":
    main()
