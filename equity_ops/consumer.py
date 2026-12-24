import io
import json
import logging
import sqlite3
from pathlib import Path

from confluent_kafka import Consumer, KafkaException
from fastavro import parse_schema, schemaless_reader

from equity_ops import storage
from equity_ops.contracts import TradeEvent

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class TradeConsumer:
    EQUITY_OPS_LAB = Path(__file__).resolve().parents[1]
    SCHEMA_PATH = EQUITY_OPS_LAB / "schemas" / "trade_event.avsc"

    def __init__(self):
        self.conn = sqlite3.connect(self.EQUITY_OPS_LAB / "db" / "trades.db")
        with self.conn:
            storage.initialise_db(self.conn)

    def close_db(self):
        self.conn.close()
    
    def receive_kafka_event(self):
        with self.SCHEMA_PATH.open(encoding="utf-8") as schema_file:
            schema = parse_schema(json.load(schema_file))

            consumer = Consumer({
                "bootstrap.servers": "localhost:9092",
                "group.id": "equity-ops-lab-reader-1",
                "auto.offset.reset": "earliest",
                "enable.auto.commit": False,
            })

            topic = "equity-ops.trades.raw"
            try:
                consumer.subscribe([topic])
                logger.info(f"Subscribed to {topic}")

                while True:
                    msg = consumer.poll(timeout=1.0)
                    if msg is None: continue

                    if msg.error():
                        raise KafkaException(msg.error())
                    else:
                        payload = msg.value()
                        if payload is None:
                            raise ValueError(
                                f"Received Kafka message with no payload from {msg.topic()}[{msg.partition()}]@{msg.offset()}"
                            )
                        stream = io.BytesIO(payload)
                        record = schemaless_reader(stream, schema)
                        if not isinstance(record, dict):
                            raise TypeError(
                                f"Expected TradeEvent record from {msg.topic()}[{msg.partition()}]@{msg.offset()}, got {type(record).__name__}"
                            )
                        event = TradeEvent(**record)
                        with self.conn:
                            storage.store_event(self.conn, event)
                        committed = consumer.commit(message=msg, asynchronous=False)
                        for partition in committed:
                            if partition.error is not None:
                                raise KafkaException(partition.error)                        
                        logger.info(f"TradeEvent: {event}")
            except KeyboardInterrupt:
                logger.info("Consumer stopped by Ctrl-c")

            finally:
                consumer.close()


if __name__ == "__main__":
    logger.info("Starting")
    tc = TradeConsumer()
    try:
        tc.receive_kafka_event()
    finally:
        tc.close_db()