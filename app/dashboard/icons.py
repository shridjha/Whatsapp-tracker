"""Category icons: the drawings, and the words that pick one for a new category.

Line drawings on a 24px grid. To add one, add an entry here; the picker page and the guess both use it.
"""
import re
import unicodedata

HEART = "M12 19.5S4 15 4 9.3A4.3 4.3 0 0 1 12 7a4.3 4.3 0 0 1 8 2.3C20 15 12 19.5 12 19.5z"

# name: (drawing, words that mean it). A word belongs to one icon only.
ICONS: dict[str, tuple[str, str]] = {
    "food": ('<path d="M5 9h12v5a5 5 0 0 1-5 5h-2a5 5 0 0 1-5-5zM17 10.5h1.2a2.3 2.3 0 0 1 0 4.6H17M9 3.5v2.5M13 3.5v2.5"/>',
             "food khana chai tea coffee cafe snack nashta breakfast खाना चाय नाश्ता"),
    "restaurant": ('<path d="M6.5 3.5V8a2.5 2.5 0 0 0 5 0V3.5M9 3.5v17M16.5 20.5v-17c-2 1.5-2.8 4.5-2.8 9h2.8"/>',
                   "restaurant dining lunch dinner tiffin swiggy zomato dhaba canteen mess takeaway"),
    "groceries": ('<path d="M4 10h16l-1.6 8.3a2 2 0 0 1-2 1.7H7.6a2 2 0 0 1-2-1.7zM8 10l3-6M16 10l-3-6M10 13.5v3M14 13.5v3"/>',
                  "grocery ration kirana sabzi sabji vegetable fruit blinkit zepto bigbasket राशन किराना सब्ज़ी सब्जी फल"),
    "milk": ('<path d="M9.5 3.5h5M10 3.5V7l-2.5 3.5V19A1.5 1.5 0 0 0 9 20.5h6a1.5 1.5 0 0 0 1.5-1.5v-8.5L14 7V3.5M7.500 14h9"/>',
             "milk doodh dairy दूध"),
    "drinks": ('<path d="M6.5 4h11l-1 6a4.5 4.5 0 0 1-9 0zM12 14.500v6M8.5 20.500h7"/>',
               "drink juice bar alcohol beer wine daru cocktail जूस"),
    "transport": ('<path d="M5 11l1.6-4.6A2 2 0 0 1 8.5 5h7a2 2 0 0 1 1.900 1.400L19 11M4 17v-4a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v4zM6 17v2M18 17v2M7.500 14h.01M16.500 14h.01"/>',
                  "transport car cab taxi auto rickshaw uber ola parking toll fastag commute गाड़ी ऑटो"),
    "petrol": ('<path d="M5 20.500V5a1.500 1.500 0 0 1 1.500-1.500h6A1.500 1.500 0 0 1 14 5v15.500M3.500 20.500h12M7.500 7h4v4h-4zM14 12h1.500a1.500 1.500 0 0 1 1.500 1.500v3a1.500 1.500 0 0 0 3 0V9l-3-3"/>',
               "petrol diesel fuel cng पेट्रोल डीज़ल"),
    "bike": ('<circle cx="6" cy="16" r="3.5"/><circle cx="18" cy="16" r="3.5"/><path d="M6 16l3.500-6.500h6L18 16M9.500 9.500l3 6.500 3-6.500M8 9.500h3M15.500 9.500l-1-3h2.500"/>',
             "bike cycle bicycle scooter scooty motorcycle साइकिल"),
    "train": ('<rect x="6" y="3.500" width="12" height="13" rx="3"/><path d="M6 10.500h12M9 13.500h.01M15 13.500h.01M8.500 16.500l-2 4M15.500 16.500l2 4"/>',
              "train metro bus railway irctc ट्रेन मेट्रो बस"),
    "travel": ('<path d="M10.500 20.500l1.500-1 1.500 1v-2l-.5-4 7 2.500v-2l-7-5V5.500a1 1 0 0 0-2 0V10l-7 5v2l7-2.500-.5 4z"/>',
               "travel trip flight holiday vacation tour hotel yatra यात्रा"),
    "rent": ('<path d="M4 11l8-7 8 7M6 9.500V19a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1V9.500M10 20v-5h4v5"/>',
             "rent home house room flat pg hostel society maintenance ghar किराया घर"),
    "repairs": ('<path d="M15.800 3.600l-2.600 2.600.8 3.800 3.800.8 2.600-2.600a5 5 0 0 1-6.200 5L8 19.400A2.400 2.400 0 0 1 4.600 16l6.200-6.200a5 5 0 0 1 5-6.200z"/>',
                "repair service servicing plumber electrician carpenter tool hardware मरम्मत"),
    "cleaning": ('<path d="M12 3.500v8M8.500 11.500h7l2 9h-11zM10.500 20.500l.5-4M13.500 20.500l-.5-4"/>',
                 "cleaning maid bai cook laundry dhobi househelp help सफ़ाई सफाई धोबी"),
    "electricity": ('<path d="M13 3.500L5.500 13.500H12l-1 7 7.500-10H12z"/>',
                    "electricity bijli power light बिजली"),
    "gas": ('<path d="M12 3.500c.5 3.500 5.500 5.500 5.500 10.500a5.500 5.500 0 0 1-11 0c0-2.500 1.300-4 2.500-5 .3 1.500 1 2.300 2 2.500-.5-3-.2-5.500 1-8z"/>',
            "gas cylinder lpg गैस सिलेंडर"),
    "water": ('<path d="M12 3.500s6.500 6.600 6.500 11a6.500 6.500 0 0 1-13 0c0-4.400 6.500-11 6.500-11z"/>',
              "water paani pani bisleri पानी"),
    "internet": ('<path d="M3.500 9.500a12 12 0 0 1 17 0M6.500 12.800a7.800 7.800 0 0 1 11 0M9.400 16a3.700 3.700 0 0 1 5.200 0M12 19h.01"/>',
                 "internet wifi broadband इंटरनेट"),
    "phone": ('<rect x="7" y="3" width="10" height="18" rx="2.200"/><path d="M11 17.800h2"/>',
              "phone mobile recharge jio airtel sim gadget electronics फ़ोन फोन मोबाइल रिचार्ज"),
    "bills": ('<path d="M6 3.500h12V20l-2-1.300-2 1.300-2-1.300L10 20l-2-1.300L6 20zM9.500 8h5M9.500 12h5"/>',
              "bill tax fee fees fine बिल"),
    "shopping": ('<path d="M6 8h12l1 11a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1zM9 10.500V7a3 3 0 0 1 6 0v3.500"/>',
                 "shopping amazon flipkart meesho mall खरीदारी"),
    "clothes": ('<path d="M8.500 4l-5 3 2 4 2-1v10h9V10l2 1 2-4-5-3a3.500 3.500 0 0 1-7 0z"/>',
                "clothes clothing kapde fashion shoe myntra tailor कपड़े"),
    "beauty": ('<circle cx="6.500" cy="7" r="2.500"/><circle cx="6.500" cy="17" r="2.500"/><path d="M8.600 8.400L20 17M8.600 15.600L20 7"/>',
               "beauty salon saloon parlour parlor haircut hair barber spa makeup grooming skincare cosmetic नाई"),
    "health": (f'<path d="{HEART}M12 9.500v5M9.500 12h5"/>',
               "health medicine dawai doctor hospital medical pharmacy dentist clinic दवाई दवा डॉक्टर"),
    "gym": ('<path d="M7 8v8M9.500 6v12M14.500 6v12M17 8v8M9.500 12h5M4.500 12H7M17 12h2.500"/>',
            "gym fitness yoga workout protein supplement जिम योग"),
    "sports": ('<circle cx="12" cy="12" r="8.500"/><path d="M12 3.500v17M3.500 12h17M6 6a8.500 8.500 0 0 1 0 12M18 6a8.500 8.500 0 0 0 0 12"/>',
               "sport cricket football badminton tennis swimming turf खेल"),
    "games": ('<path d="M8 7.500h8a5 5 0 0 1 4.900 4l.6 3.500a2.500 2.500 0 0 1-4.400 2l-1.600-2h-7l-1.600 2a2.500 2.500 0 0 1-4.400-2l.6-3.500a5 5 0 0 1 4.900-4zM8.500 10v3M7 11.500h3M15.500 11.500h.01"/>',
              "game gaming playstation xbox steam"),
    "music": ('<circle cx="7.500" cy="17.500" r="2.500"/><circle cx="16.500" cy="15.500" r="2.500"/><path d="M10 17.500v-11l9-2v11"/>',
              "music spotify concert guitar संगीत"),
    "entertainment": ('<path d="M4 7h16v3.200a1.900 1.900 0 0 0 0 3.600V17H4v-3.200a1.900 1.900 0 0 0 0-3.600zM14 7.500v1.500M14 11.300v1.500M14 15v1.500"/>',
                      "entertainment movie film cinema netflix ott subscription hotstar fun फिल्म"),
    "books": ('<path d="M12 6.500c-1.500-1.500-4-2-8-2V18c4 0 6.500.5 8 2 1.500-1.500 4-2 8-2V4.500c-4 0-6.500.5-8 2zM12 6.500V20"/>',
              "book education school college course tuition coaching study stationery exam किताब पढ़ाई स्कूल"),
    "kids": ('<path d="M12 3.500a5.500 5.500 0 0 1 5.500 5.700c0 3.300-2.700 6.300-5.500 6.300s-5.500-3-5.500-6.300A5.500 5.500 0 0 1 12 3.500zM12 15.500c0 2-1.500 2-1.500 3.500 0 1 .7 1.500 1.500 1.500"/>',
             "kid kids baby child children bachche diaper toy daycare बच्चे"),
    "pets": ('<path d="M12 12c2.500 0 5 2.500 5 5a2.500 2.500 0 0 1-2.500 2.500c-1 0-1.500-.5-2.500-.5s-1.500.5-2.500.5A2.500 2.500 0 0 1 7 17c0-2.500 2.500-5 5-5z"/><circle cx="5.500" cy="11.500" r="1.500"/><circle cx="9.500" cy="7" r="1.600"/><circle cx="14.500" cy="7" r="1.600"/><circle cx="18.500" cy="11.500" r="1.500"/>',
             "pet dog cat vet kutta कुत्ता"),
    "gifts": ('<path d="M4.500 8.500h15v4h-15zM6 12.500V20h12v-7.500M12 8.500V20M12 8.500c-3 0-4.500-1.200-4.500-2.700A1.900 1.900 0 0 1 9.400 4C11 4 12 6 12 8.500zM12 8.500c3 0 4.500-1.200 4.500-2.700A1.900 1.900 0 0 0 14.600 4C13 4 12 6 12 8.500z"/>',
              "gift present shagun wedding shaadi rakhi तोहफ़ा शादी"),
    "party": ('<path d="M5 20v-6a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v6M3.500 20h17M5 16c1.200 1 2.300 1 3.500 0s2.300-1 3.500 0 2.300 1 3.500 0 2.300-1 3.500 0M12 12V8.500M12 5.500v-1"/>',
              "party birthday cake celebration friend diwali holi festival जन्मदिन त्योहार"),
    "temple": ('<path d="M3.500 13.500h17c-.8 3.700-4 6-8.500 6s-7.700-2.300-8.500-6zM12 11c-1.600 0-2.500-1-2.500-2.400 0-2.100 2-2.600 2.500-5.100.5 2.500 2.500 3 2.500 5.100C14.500 10 13.600 11 12 11z"/>',
               "temple mandir puja pooja prasad chadhava seva मंदिर पूजा प्रसाद"),
    "giving": (f'<path d="{HEART}"/>',
               "giving donation daan charity ngo family parents mummy papa दान परिवार"),
    "savings": ('<ellipse cx="12" cy="6.500" rx="7" ry="3"/><path d="M5 6.500V12c0 1.700 3.100 3 7 3s7-1.300 7-3V6.500M5 12v5.500c0 1.700 3.100 3 7 3s7-1.300 7-3V12"/>',
                "saving savings investment sip mutual stock gold fd ppf बचत निवेश"),
    "bank": ('<path d="M4 9.500L12 4l8 5.500zM6 9.500V17M10 9.500V17M14 9.500V17M18 9.500V17M5 17h14M4 20h16"/>',
             "bank loan emi credit card udhaar interest बैंक लोन उधार"),
    "insurance": ('<path d="M12 3.500L19 6v5.500c0 4.500-3 7.500-7 9-4-1.500-7-4.500-7-9V6zM9 12l2.200 2.200 4-4.200"/>',
                  "insurance lic policy बीमा"),
    "work": ('<rect x="4" y="8" width="16" height="11" rx="2"/><path d="M9 8V6a1.500 1.500 0 0 1 1.500-1.500h3A1.500 1.500 0 0 1 15 6v2M4 13h16"/>',
             "work office business job client laptop software काम ऑफिस"),
    "garden": ('<path d="M8 18.500C15 19 20 14 19.500 4.500 10 5 5 10 5 19M5 20.500c1-5 4-8.500 8.500-10.500"/>',
               "garden plant flower nursery farm पौधे फूल"),
}
ICONS = {name: (re.sub(r"(\.\d*[1-9])0+(?=\D)", r"\1", svg), words) for name, (svg, words) in ICONS.items()}
OTHER = "other"  # three dots: only the Other category
DRAWINGS = {name: svg for name, (svg, _) in ICONS.items()} | {
    OTHER: '<path d="M6 12h.01M12 12h.01M18 12h.01" stroke-width="3"/>'
}
_BY_WORD = {word: name for name, (_, words) in ICONS.items() for word in words.split()}


def guess(name: str) -> str | None:
    """The icon for a category name, from the first word we know: 'Petrol & CNG' → 'petrol'. None if none fits."""
    for word in re.split(r"[\s&/,+().\-]+", unicodedata.normalize("NFC", name.lower())):
        for form in (word, word.removesuffix("s"), word.removesuffix("ies") + "y"):
            if form in _BY_WORD:
                return _BY_WORD[form]
    return None


def letter(name: str) -> str:
    """The first letter, for a name we can't draw. Hindi vowel signs stay with it: 'ज़ुम्बा' → 'ज़ु'."""
    start = next((i for i, ch in enumerate(name) if ch.isalnum()), 0)
    end = start + 1
    while end < len(name) and unicodedata.category(name[end]).startswith("M"):
        end += 1
    return name[start:end].upper()
