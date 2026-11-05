import { Aedes } from 'aedes';
import serverFactory from 'aedes-server-factory';

const { createServer } = serverFactory;
const broker = await Aedes.createBroker();
const mqttServer = createServer(broker);
const websocketServer = createServer(broker, { ws: true });

const listen = (server, port) => new Promise((resolve, reject) => {
  server.once('error', reject);
  server.listen(port, '127.0.0.1', () => {
    server.removeListener('error', reject);
    resolve();
  });
});

const mqttPort = Number(process.env.MQTT_PORT || 1883);
const websocketPort = Number(process.env.MQTT_WS_PORT || 9001);

await Promise.all([
  listen(mqttServer, mqttPort),
  listen(websocketServer, websocketPort),
]);

console.log(`MQTT broker listening on 127.0.0.1:${mqttPort}`);
console.log(`MQTT WebSocket broker listening on 127.0.0.1:${websocketPort}`);

const shutdown = () => {
  mqttServer.close();
  websocketServer.close();
  broker.close(() => process.exit(0));
};

process.once('SIGINT', shutdown);
process.once('SIGTERM', shutdown);
