import re
import unicodedata
from typing import Optional


_RELEVANT_TERMS = (
    # Placas de vídeo
    "placa de video", "gpu", "geforce", "rtx", "gtx", "radeon", "rx 550",
    "rx 580", "rx 6600", "rx 6650", "rx 6750", "rx 7600", "rx 7700", "rx 7800",
    "rtx 3050", "rtx 3060", "rtx 4060", "rtx 4070", "rtx 4080", "rtx 4090",
    # Processadores e placas-mãe
    "processador", "cpu", "ryzen", "intel core", "core i3", "core i5",
    "core i7", "core i9", "threadripper", "xeon",
    "placa mae", "motherboard", "b450", "b550", "a520", "x570", "x670",
    "b650", "h610", "b660", "b760", "z790", "am4", "am5", "lga 1700", "lga 1200",
    # Memória e armazenamento
    "memoria ram", "ddr3", "ddr4", "ddr5", "sodimm",
    "ssd", "nvme", "m 2", "hd interno", "hd externo", "pendrive", "pen drive",
    "cartao microsd", "cartao de memoria",
    # Energia, refrigeração e gabinete
    "gabinete gamer", "gabinete pc", "fonte atx", "fonte pc", "fonte modular",
    "fonte 500w", "fonte 550w", "fonte 600w", "fonte 650w", "fonte 750w", "fonte 850w",
    "water cooler", "cooler cpu", "air cooler", "ventoinha pc", "fan argb", "pasta termica",
    "nobreak", "no break", "filtro de linha",
    # Periféricos e redes
    "mouse", "teclado", "keyboard", "monitor", "headset", "fone gamer",
    "webcam", "microfone", "mousepad", "mouse pad", "controle gamer",
    "gamepad", "joystick", "volante gamer", "mesa digitalizadora",
    "placa de captura", "roteador", "switch gigabit", "placa de rede", "adaptador wifi",
    # Computadores
    "pc gamer", "computador gamer", "desktop gamer", "notebook gamer", "mini pc",
    # Componentes eletrônicos / prototipagem
    "arduino", "raspberry pi", "esp32", "esp8266", "multimetro", "estacao de solda",
    "protoboard", "osciloscopio", "microcontrolador",
)

_EXCLUDED_TERMS = (
    "livro", "livros", "apostila", "ebook", "e book", "revista", "enciclopedia",
    "infantil", "crianca", "criancas", "brinquedo", "brinquedos", "educativo",
    "bebe", "bebes", "baby", "kids", "toy", "toys", "children", "child", "juguete",
    "juguetes", "ninos", "ninas", "pelucia", "boneco", "boneca",
    "capa", "capas", "case", "cases", "pelicula", "adesivo", "skin",
    "suporte", "suportes", "support", "stand", "stands", "funda",
    "fundas", "estuche", "estuches", "soporte", "soportes",
    "guitarra", "violao", "contrabaixo", "baixo eletrico", "ukulele", "piano",
    "teclado musical", "teclado yamaha", "fonte para teclado", "sintetizador",
    "bateria acustica", "bateria eletronica", "processador de alimentos",
    "processador eletrico de alimentos", "multiprocessador", "triturador",
    "liquidificador", "batedeira", "airfryer", "geladeira", "fogao", "microondas",
    "interface de audio", "placa de audio", "mesa de som", "monitor de audio",
    "amplificador de guitarra", "amplificador de baixo", "pedal de guitarra",
    "camiseta", "tenis", "sapato", "calca", "vestido", "perfume", "sofa", "colchao",
)

_NON_TECH_QUERY_TERMS = (
    "roupa", "camiseta", "tenis", "sapato", "vestido", "perfume", "maquiagem",
    "geladeira", "fogao", "sofa", "cama", "colchao", "panela", "brinquedo",
    "livro", "bicicleta", "moto", "carro", "racao", "remedio",
)

_DEAL_CATEGORY_TERMS = {
    "pc": (
        "placa de video", "gpu", "geforce", "rtx", "gtx", "radeon", "rx 580",
        "rx 6600", "rx 7600", "processador", "cpu", "ryzen", "intel core",
        "memoria ram", "ddr3", "ddr4", "ddr5", "ssd", "nvme", "hd interno",
        "placa mae", "motherboard", "b450", "b550", "b650", "b760",
        "gabinete gamer", "gabinete pc", "fonte atx", "fonte pc", "water cooler",
        "cooler cpu", "pc gamer", "computador gamer", "desktop gamer", "notebook gamer",
    ),
    "peripherals": (
        "mouse", "teclado", "keyboard", "monitor", "headset", "fone gamer",
        "webcam", "microfone", "mousepad", "mouse pad", "controle gamer",
        "gamepad", "joystick", "volante gamer", "mesa digitalizadora", "placa de captura",
    ),
}


def _normalize_title(title: str) -> str:
    decomposed = unicodedata.normalize("NFKD", title.casefold())
    without_accents = "".join(
        char for char in decomposed if not unicodedata.combining(char)
    )
    return re.sub(r"[^a-z0-9]+", " ", without_accents).strip()


def is_allowed_search_query(query: Optional[str]) -> bool:
    """Rejects obvious non-electronics queries before spending SerpApi credits."""
    if not query or len(query.strip()) < 2:
        return False
    normalized = f" {_normalize_title(query)} "
    return not any(f" {term} " in normalized for term in _NON_TECH_QUERY_TERMS)


def is_relevant_product(title: Optional[str]) -> bool:
    if not title:
        return False

    normalized = f" {_normalize_title(title)} "
    if any(f" {term} " in normalized for term in _EXCLUDED_TERMS):
        return False
    return any(f" {term} " in normalized for term in _RELEVANT_TERMS)


def is_product_in_deal_category(title: Optional[str], category: str) -> bool:
    if not title:
        return False

    terms = _DEAL_CATEGORY_TERMS.get(category)
    if terms is None:
        return False

    normalized = f" {_normalize_title(title)} "
    if any(f" {term} " in normalized for term in _EXCLUDED_TERMS):
        return False
    return any(f" {term} " in normalized for term in terms)