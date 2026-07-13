import json
import os
import socket
import threading
from typing import Optional

HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "5000"))


class TicTacToeServer:
    """Servidor TCP para una partida de Tic Tac Toe 4x4x4 con dos jugadores."""

    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port
        self.server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

        self.lock = threading.RLock()
        self.clients: list[Optional[socket.socket]] = [None, None]
        self.addresses: list[Optional[tuple[str, int]]] = [None, None]
        self.send_locks = [threading.Lock(), threading.Lock()]

        self.winning_lines = self._create_winning_lines()
        self._reset_game_locked()

    @staticmethod
    def _index(z: int, y: int, x: int) -> int:
        return z * 16 + y * 4 + x

    def _create_winning_lines(self) -> list[list[int]]:
        """Crea las 76 líneas ganadoras posibles de un tablero 4x4x4."""
        lines: list[list[int]] = []

        # 48 líneas rectas: 16 por cada eje.
        for z in range(4):
            for y in range(4):
                lines.append([self._index(z, y, x) for x in range(4)])

        for z in range(4):
            for x in range(4):
                lines.append([self._index(z, y, x) for y in range(4)])

        for y in range(4):
            for x in range(4):
                lines.append([self._index(z, y, x) for z in range(4)])

        # 24 diagonales de planos: 8 por cada orientación.
        for z in range(4):
            lines.append([self._index(z, i, i) for i in range(4)])
            lines.append([self._index(z, i, 3 - i) for i in range(4)])

        for x in range(4):
            lines.append([self._index(i, i, x) for i in range(4)])
            lines.append([self._index(i, 3 - i, x) for i in range(4)])

        for y in range(4):
            lines.append([self._index(i, y, i) for i in range(4)])
            lines.append([self._index(i, y, 3 - i) for i in range(4)])

        # 4 diagonales que atraviesan el cubo completo.
        lines.append([self._index(i, i, i) for i in range(4)])
        lines.append([self._index(i, i, 3 - i) for i in range(4)])
        lines.append([self._index(i, 3 - i, i) for i in range(4)])
        lines.append([self._index(3 - i, i, i) for i in range(4)])

        return lines

    def _reset_game_locked(self) -> None:
        self.board = [0] * 64
        self.turn = 0
        self.game_over = False
        self.winner: Optional[int] = None
        self.win_line: list[int] = []

    def _both_players_connected_locked(self) -> bool:
        return self.clients[0] is not None and self.clients[1] is not None

    def _state_locked(self) -> dict:
        return {
            "type": "state",
            "board": self.board.copy(),
            "turn": self.turn,
            "started": self._both_players_connected_locked(),
            "game_over": self.game_over,
            "winner": self.winner,
            "win_line": self.win_line.copy(),
        }

    def _find_winning_line_locked(self, mark: int) -> list[int]:
        for line in self.winning_lines:
            if all(self.board[index] == mark for index in line):
                return line
        return []

    def send(self, player: int, message: dict) -> bool:
        data = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")

        with self.lock:
            connection = self.clients[player]

        if connection is None:
            return False

        try:
            with self.send_locks[player]:
                connection.sendall(data)
            return True
        except OSError:
            return False

    def broadcast(self, message: dict) -> None:
        for player in (0, 1):
            self.send(player, message)

    def handle_move(self, player: int, index: object) -> None:
        error: Optional[str] = None
        state: Optional[dict] = None

        with self.lock:
            if not self._both_players_connected_locked():
                error = "Todavía falta el segundo jugador."
            elif self.game_over:
                error = "La partida ya terminó. Presiona Nueva partida."
            elif player != self.turn:
                error = "No es tu turno."
            elif not isinstance(index, int) or isinstance(index, bool):
                error = "La jugada recibida no es válida."
            elif index < 0 or index >= 64:
                error = "La casilla está fuera del tablero."
            elif self.board[index] != 0:
                error = "Esa casilla ya está ocupada."
            else:
                mark = -1 if player == 0 else 1
                self.board[index] = mark
                winning_line = self._find_winning_line_locked(mark)

                if winning_line:
                    self.game_over = True
                    self.winner = player
                    self.win_line = winning_line
                elif all(value != 0 for value in self.board):
                    self.game_over = True
                    self.winner = None
                    self.win_line = []
                else:
                    self.turn = 1 - self.turn

                state = self._state_locked()

        if error is not None:
            self.send(player, {"type": "error", "message": error})
        elif state is not None:
            self.broadcast(state)

    def handle_reset(self, player: int) -> None:
        with self.lock:
            if not self._both_players_connected_locked():
                error = "No se puede iniciar otra partida sin dos jugadores."
                state = None
            elif not self.game_over:
                error = "La partida actual todavía no ha terminado."
                state = None
            else:
                error = None
                self._reset_game_locked()
                state = self._state_locked()

        if error:
            self.send(player, {"type": "error", "message": error})
        elif state:
            self.broadcast({
                "type": "status",
                "message": f"El jugador {player + 1} inició una nueva partida.",
            })
            self.broadcast(state)

    def handle_message(self, player: int, message: dict) -> None:
        message_type = message.get("type")

        if message_type == "move":
            self.handle_move(player, message.get("index"))
        elif message_type == "reset":
            self.handle_reset(player)
        elif message_type == "ping":
            self.send(player, {"type": "pong"})
        else:
            self.send(player, {
                "type": "error",
                "message": "El servidor recibió un mensaje desconocido.",
            })

    def client_loop(self, player: int, connection: socket.socket) -> None:
        try:
            with connection.makefile("r", encoding="utf-8", newline="\n") as reader:
                for line in reader:
                    line = line.strip()
                    if not line:
                        continue

                    try:
                        message = json.loads(line)
                    except json.JSONDecodeError:
                        self.send(player, {
                            "type": "error",
                            "message": "Se recibió información dañada o incompleta.",
                        })
                        continue

                    if not isinstance(message, dict):
                        self.send(player, {
                            "type": "error",
                            "message": "El mensaje debe tener formato de objeto JSON.",
                        })
                        continue

                    self.handle_message(player, message)
        except (ConnectionResetError, OSError):
            pass
        finally:
            self.disconnect(player, connection)

    def disconnect(self, player: int, connection: socket.socket) -> None:
        should_notify = False

        with self.lock:
            if self.clients[player] is connection:
                self.clients[player] = None
                self.addresses[player] = None
                self._reset_game_locked()
                should_notify = True

        try:
            connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        connection.close()

        if should_notify:
            print(f"Jugador {player + 1} desconectado.")
            self.broadcast({
                "type": "opponent_left",
                "message": "El otro jugador se desconectó. Esperando un reemplazo...",
            })
            with self.lock:
                state = self._state_locked()
            self.broadcast(state)

    def accept_client(self, connection: socket.socket, address: tuple[str, int]) -> None:
        with self.lock:
            try:
                player = self.clients.index(None)
            except ValueError:
                player = -1

            if player >= 0:
                self.clients[player] = connection
                self.addresses[player] = address
                if self._both_players_connected_locked():
                    self._reset_game_locked()
                state = self._state_locked()
            else:
                state = None

        if player < 0:
            try:
                data = json.dumps({
                    "type": "full",
                    "message": "La partida ya tiene dos jugadores.",
                }, ensure_ascii=False).encode("utf-8") + b"\n"
                connection.sendall(data)
            finally:
                connection.close()
            return

        symbol = "X" if player == 0 else "O"
        print(f"Jugador {player + 1} ({symbol}) conectado desde {address[0]}:{address[1]}")

        self.send(player, {
            "type": "welcome",
            "player": player,
            "symbol": symbol,
            "message": f"Eres el jugador {player + 1} y utilizas {symbol}.",
        })

        if state["started"]:
            self.broadcast({
                "type": "status",
                "message": "Los dos jugadores están conectados. Comienza el jugador 1 (X).",
            })
        else:
            self.send(player, {
                "type": "status",
                "message": "Conectado. Esperando al segundo jugador...",
            })

        self.broadcast(state)

        thread = threading.Thread(
            target=self.client_loop,
            args=(player, connection),
            daemon=True,
        )
        thread.start()

    def run(self) -> None:
        self.server_socket.bind((self.host, self.port))
        self.server_socket.listen(10)
        print(f"Servidor escuchando en {self.host}:{self.port}")
        print("Presiona Ctrl+C para cerrarlo.")

        try:
            while True:
                connection, address = self.server_socket.accept()
                connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                self.accept_client(connection, address)
        except KeyboardInterrupt:
            print("\nCerrando servidor...")
        finally:
            with self.lock:
                connections = [client for client in self.clients if client is not None]
                self.clients = [None, None]

            for connection in connections:
                try:
                    connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                connection.close()

            self.server_socket.close()


if __name__ == "__main__":
    TicTacToeServer(HOST, PORT).run()
