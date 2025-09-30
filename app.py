from flask import Flask, render_template, request
import os
from langchain.chat_models import ChatOpenAI
from langchain.agents import initialize_agent, Tool
import re
from datetime import datetime, timedelta
import requests
from amadeus import Client, ResponseError


app = Flask(__name__)


# Initialize Amadeus Client
amadeus = Client(
    
)

def find_flights_with_prices(departure: str, destination: str, departure_date: str, return_date: str = None, limit: int = 5):
    try:
        # Build request params
        params = {
            "originLocationCode": departure,
            "destinationLocationCode": destination,
            "departureDate": departure_date,
            "adults": 1,
            "max": limit,
            "currencyCode": "ZAR"
        }
        if return_date:
            params["returnDate"] = return_date

        print("🔍 Sending request with params:", params)  # Debug print

        response = amadeus.shopping.flight_offers_search.get(**params)
        flights = []
        for offer in response.data:
            price = offer["price"]["total"]
            itineraries = offer["itineraries"]

            flights.append({
                "airline": offer["validatingAirlineCodes"][0],
                "price (ZAR)": float(price),
                "departure": itineraries[0]["segments"][0]["departure"]["iataCode"],
                "departure_time": itineraries[0]["segments"][0]["departure"]["at"],
                "arrival": itineraries[0]["segments"][-1]["arrival"]["iataCode"],
                "arrival_time": itineraries[0]["segments"][-1]["arrival"]["at"]
            })

        return flights

    except ResponseError as error:
        print("❌ Amadeus API error:", error)
        return []

def flight_tool_wrapper(user_input: str):
    """
    Example input:
    'Plan a holiday under R5000 from JNB to CPT on 2025-09-15'
    """

    # --- Extract budget in Rands ---
    budget_match = re.search(r"R(\d+)", user_input)
    budget = int(budget_match.group(1)) if budget_match else 5000

    # --- Extract departure + destination IATA codes ---
    codes = re.findall(r"\b[A-Z]{3}\b", user_input)
    departure = codes[0] if len(codes) > 0 else "JNB"
    destination = codes[1] if len(codes) > 1 else "CPT"

    # --- Extract departure date (YYYY-MM-DD) ---
    date_match = re.search(r"(\d{4}-\d{2}-\d{2})", user_input)
    departure_date = date_match.group(1) if date_match else (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")

    # --- Call your Amadeus-powered flight search ---
    flights = find_flights_with_prices(
        departure=departure,
        destination=destination,
        departure_date=departure_date,
        limit=5
    )
    
    # --- Filter by budget if price is present ---
    filtered = []
    for f in flights:
        try:
            price = float(f.get("price (ZAR)", 0))
        except (ValueError, TypeError):
            price = 0

        if price and price <= budget:
            f["within_budget"] = f"✅ under R{budget}"
            filtered.append(f)
        else:
            f["within_budget"] = f"❌ exceeds R{budget}"


        return filtered if filtered else flights


def find_hotels(budget: float, city: str):
    """
    Find hotels in a given city within a budget using Booking.com RapidAPI.
    Steps:
    1. Search destination ID for the city
    2. Use destination ID to fetch hotel offers
    3. Filter by budget
    """
    # Step 1: Get destination ID
    dest_url = f"https://{RAPIDAPI_HOST}/api/v1/hotels/searchDestination"
    headers = {
        "x-rapidapi-host": RAPIDAPI_HOST,
        "x-rapidapi-key": RAPIDAPI_KEY
    }
    dest_params = {"query": city}
    dest_response = requests.get(dest_url, headers=headers, params=dest_params).json()

    if not dest_response.get("status") or not dest_response.get("data"):
        return []

    # Pick the first destination match
    dest_id = dest_response["data"][0]["dest_id"]

    # Step 2: Search hotels for that destination
    hotels_url = f"https://{RAPIDAPI_HOST}/api/v1/hotels/searchHotels"
    hotel_params = {
        "dest_id": dest_id,
        "search_type": "city",
        "adults": 1,
        "rooms": 1,
        "checkin_date": "2025-09-01",   # ⚠️ static date → can be parameterized
        "checkout_date": "2025-09-05",  # ⚠️ static date → can be parameterized
        "currency_code": "ZAR"
    }

    hotel_response = requests.get(hotels_url, headers=headers, params=hotel_params).json()

    hotels = []
    for hotel in hotel_response.get("data", []):
        price = hotel.get("priceBreakdown", {}).get("grossPrice", {}).get("value", 0)
        if price and price <= budget:
            hotels.append({
                "name": hotel.get("property", {}).get("name"),
                "price": price,
                "currency": hotel.get("priceBreakdown", {}).get("grossPrice", {}).get("currency"),
                "location": hotel.get("property", {}).get("address"),
                "image": hotel.get("property", {}).get("photoUrls", [None])[0]
            })

    return hotels


def hotel_tool_wrapper(user_input: str):
    """
    Expects user input like:
    'Plan a holiday under R1000 in Cape Town'
    or
    'Find hotels in Cape Town under R2000'
    """
    import re

    # --- Extract budget (supports Rands or $) ---
    budget_match = re.search(r"[R\$](\d+)", user_input)
    budget = int(budget_match.group(1)) if budget_match else 5000

    # --- Extract city (supporting 1–2 words) ---
    # Directly check for 'Cape Town' first
    if re.search(r"\bCape\s+Town\b", user_input, re.IGNORECASE):
        city = "Cape Town"
    else:
        # Otherwise, look for last 1–2 capitalized words
        city_match = re.findall(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?\b", user_input)
        city = city_match[-1] if city_match else "Cape Town"

    # --- Call real hotel API ---
    hotels = find_hotels(budget, city)

    # --- Fallback if API gives nothing ---
    if not hotels:
        hotels = [
                    {"name": f"{city} Grand Hotel", "price": 4200, "currency": "R", "location": city, "stars": 5},
                    {"name": f"{city} Central Boutique", "price": 2600, "currency": "R", "location": city, "stars": 4},
                    {"name": f"{city} Comfort Suites", "price": 1800, "currency": "R", "location": city, "stars": 3},
                    {"name": f"{city} Budget Inn", "price": 950, "currency": "R", "location": city, "stars": 2},
                    {"name": f"{city} Travelers Hostel", "price": 450, "currency": "R", "location": city, "stars": 1},
                ]

    return hotels

def plan_itinerary(budget):
    # Ensure budget is a float
    try:
        remaining_budget = float(budget)
    except (ValueError, TypeError):
        remaining_budget = 0
    
    activities = [
        {"name": "Casino", "price": 1500},
        {"name": "City Tour", "price": 500},
        {"name": "Museum Visit", "price": 300}
    ]
    
    itinerary = []
    
    for activity in activities:
        try:
            price = float(activity["price"])  # ensure price is numeric
        except (ValueError, TypeError):
            price = 0
        
        if price <= remaining_budget:
            itinerary.append(activity)
            remaining_budget -= price
    
    return itinerary

def itinerary_tool_wrapper(user_input: str):
    """
    Expects user input like:
    - 'Plan activities under R1500'
    - 'I have a budget of R2000 for activities'
    
    Returns a list of planned activities within the budget.
    """
    import re

    # --- Extract budget (supports Rands or $) ---
    budget_match = re.search(r"[R\$](\d+)", user_input)
    budget = float(budget_match.group(1)) if budget_match else 1000

    # --- Call the real plan_itinerary function ---
    itinerary = plan_itinerary(budget)

    # --- Fallback if no activities fit ---
    if not itinerary:
        itinerary = [{"name": "Self-guided Walk", "price": 0}]

    return itinerary

# Example function simulating your coordinator.run()
def get_holiday_plan(user_request):
    # Replace this with: holiday_plan = coordinator.run(user_request)
    llm = ChatOpenAI(temperature=0.3, model_name="gpt-4o-mini")

    flight_tool = Tool(
        name="FlightTool",
        func=flight_tool_wrapper,
        description="Finds flights under the given budget."
    )

    hotel_tool = Tool(
        name="HotelTool",
        func=hotel_tool_wrapper,
        description="Finds hotels under the given budget."
    )

    itinerary_tool = Tool(
        name="ItineraryTool",
        func=itinerary_tool_wrapper,
        description="Creates a daily itinerary for the holiday."
    )

    tools = [flight_tool, hotel_tool, itinerary_tool]

    coordinator = initialize_agent(
        tools=tools,
        llm=llm,
        agent_type="zero-shot-react-description",
        verbose=True
    )

    holiday_plan = coordinator.run(user_request)
    print(holiday_plan)
    return holiday_plan

# Home page
@app.route("/", methods=["GET", "POST"])
def home():
    plan = ""
    if request.method == "POST":
        budget = request.form.get("budget")
        departure = request.form.get("departure")
        destination = request.form.get("destination")
        city = request.form.get("city")
        departure_date = request.form.get("departure_date")

        user_request = (
            f"Plan a holiday under R{budget} from {departure} to {destination} "
            f"on {departure_date}, including flights, hotel in {city}, and activities. "
            "All prices should be displayed in South African Rands (R)."
            "Return the final answer as raw HTML markup only, without using Markdown code fences "
            "Use <h3> for the main section headings and <h4> for subheadings instead of <h1>/<h2>. "
            "and without wrapping it inside ```html."
        )

        plan = get_holiday_plan(user_request)

    return render_template("index.html", plan=plan)

if __name__ == "__main__":
    app.run(debug=True)
