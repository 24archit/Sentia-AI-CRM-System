"""Starting points per trade. Every business can edit stages and fields afterwards."""


def _f(key, label, type_="text", options=None):
    return {"key": key, "label": label, "type": type_, **({"options": options} if options else {})}


def _i(label, stages, fields, categories, item="Product"):
    return {"label": label, "stages": stages, "deal_fields": fields,
            "ticket_categories": categories, "item_name": item}  # fmt: skip


INDUSTRIES = {
    "retail": _i("Retail and kirana", ["Enquiry", "Order taken", "Packed", "Delivered"],
        [_f("delivery_slot", "Delivery slot"), _f("payment_mode", "Payment", "select", ["UPI", "Cash", "Card", "Credit"])],
        ["Order", "Delivery", "Return or exchange", "Payment", "Product question"]),
    "wholesale": _i("Wholesale and distribution", ["Enquiry", "Rate shared", "Order confirmed", "Dispatched"],
        [_f("quantity", "Quantity", "number"), _f("credit_days", "Credit days", "number"), _f("transporter", "Transporter")],
        ["Order", "Dispatch", "Short or damaged supply", "Credit and payment", "Rates"]),
    "manufacturing": _i("Manufacturing", ["Enquiry", "Drawing or sample", "Quotation", "Negotiation", "Purchase order"],
        [_f("specification", "Specification"), _f("moq", "Minimum quantity", "number"), _f("lead_time", "Lead time (days)", "number")],
        ["Quality complaint", "Dispatch", "Technical query", "Billing", "Warranty"]),
    "real_estate": _i("Real estate", ["Enquiry", "Qualified", "Site visit", "Negotiation", "Booking"],
        [_f("property_type", "Property type", "select", ["Flat", "Plot", "Villa", "Shop", "Office"]), _f("locality", "Preferred locality"), _f("bedrooms", "Bedrooms", "number"), _f("loan_needed", "Loan needed", "select", ["Yes", "No"])],
        ["Site visit", "Documentation", "Payment schedule", "Possession", "Maintenance"], "Property"),
    "education": _i("Education and coaching", ["Enquiry", "Counselling", "Demo class", "Fee discussion", "Admission"],
        [_f("course", "Course"), _f("batch", "Batch"), _f("parent_name", "Parent name")],
        ["Admission", "Fees", "Class schedule", "Study material", "Certificate"], "Course"),
    "healthcare": _i("Clinic and healthcare", ["Enquiry", "Appointment", "Consulted", "Treatment plan"],
        [_f("service", "Service"), _f("preferred_doctor", "Preferred doctor"), _f("appointment_on", "Appointment date", "date")],
        ["Appointment", "Reports", "Billing", "Feedback", "General"], "Service"),
    "salon": _i("Salon, spa and wellness", ["Enquiry", "Booked", "Visited"],
        [_f("service", "Service"), _f("stylist", "Preferred stylist"), _f("appointment_on", "Appointment date", "date")],
        ["Booking", "Service quality", "Package", "Billing"], "Service"),
    "fitness": _i("Gym and fitness", ["Enquiry", "Trial", "Plan discussion", "Member"],
        [_f("goal", "Goal"), _f("plan", "Plan"), _f("batch_time", "Preferred time")],
        ["Membership", "Trainer", "Facility", "Billing"], "Plan"),
    "restaurant": _i("Restaurant and catering", ["Enquiry", "Menu shared", "Tasting", "Advance paid"],
        [_f("event_on", "Event date", "date"), _f("guests", "Guests", "number"), _f("food_preference", "Food", "select", ["Veg", "Non-veg", "Jain", "Mixed"])],
        ["Booking", "Food quality", "Delivery", "Billing", "Feedback"], "Dish or package"),
    "travel": _i("Travel and hospitality", ["Enquiry", "Itinerary sent", "Negotiation", "Advance paid", "Booked"],
        [_f("destination", "Destination"), _f("travel_on", "Travel date", "date"), _f("travellers", "Travellers", "number")],
        ["Booking change", "Cancellation", "Refund", "Visa and documents", "On-trip help"], "Package"),
    "automotive": _i("Automotive sales and service", ["Enquiry", "Test drive", "Quotation", "Finance", "Booking"],
        [_f("vehicle", "Vehicle"), _f("registration", "Registration number"), _f("exchange", "Exchange", "select", ["Yes", "No"])],
        ["Service booking", "Spare parts", "Warranty", "Billing", "Insurance"], "Vehicle or part"),
    "construction": _i("Construction and interiors", ["Enquiry", "Site measurement", "Estimate", "Negotiation", "Work order"],
        [_f("site_address", "Site address"), _f("area_sqft", "Area (sq ft)", "number"), _f("start_on", "Start date", "date")],
        ["Site issue", "Material", "Delay", "Payment stage", "Snag list"], "Item of work"),
    "professional": _i("CA, legal and consulting", ["Enquiry", "Consultation", "Engagement letter", "Onboarded"],
        [_f("matter", "Matter or service"), _f("due_on", "Statutory due date", "date")],
        ["Filing", "Documents needed", "Notice", "Fees", "General advice"], "Service"),
    "agency": _i("IT, software and agencies", ["Lead", "Discovery", "Proposal", "Negotiation", "Contract"],
        [_f("scope", "Scope"), _f("billing", "Billing", "select", ["Fixed", "Monthly", "Hourly"])],
        ["Bug", "Change request", "Access", "Billing", "Question"], "Service"),
    "finance": _i("Insurance, loans and finance", ["Lead", "Needs analysis", "Documents", "Application", "Sanctioned or issued"],
        [_f("product_type", "Product type"), _f("cover_or_amount", "Cover or loan amount", "number"), _f("renewal_on", "Renewal date", "date")],
        ["Claim", "Renewal", "Documents", "Premium or EMI", "Cancellation"], "Plan"),
    "logistics": _i("Transport and logistics", ["Enquiry", "Rate shared", "Confirmed", "In transit"],
        [_f("origin", "From"), _f("destination", "To"), _f("vehicle_type", "Vehicle type"), _f("weight_kg", "Weight (kg)", "number")],
        ["Tracking", "Delay", "Damage", "Proof of delivery", "Billing"], "Service"),
    "agriculture": _i("Agriculture and agri inputs", ["Enquiry", "Field visit", "Quotation", "Order"],
        [_f("crop", "Crop"), _f("acreage", "Acres", "number"), _f("village", "Village")],
        ["Product usage", "Delivery", "Quality", "Payment", "Subsidy"]),
    "ecommerce": _i("Online store and D2C", ["Enquiry", "Cart or quote", "Ordered", "Delivered"],
        [_f("order_id", "Order ID"), _f("marketplace", "Channel")],
        ["Order status", "Return", "Refund", "Damaged item", "Product question"]),
    "events": _i("Events and weddings", ["Enquiry", "Meeting", "Proposal", "Advance paid"],
        [_f("event_on", "Event date", "date"), _f("venue", "Venue"), _f("guests", "Guests", "number")],
        ["Booking", "Vendor", "Change request", "Payment"], "Package"),
    "home_services": _i("Repairs and home services", ["Enquiry", "Visit scheduled", "Estimate", "Work done"],
        [_f("service", "Service"), _f("address", "Address"), _f("visit_on", "Visit date", "date")],
        ["Reschedule", "Repeat problem", "Technician", "Billing", "Warranty"], "Service"),
    "ngo": _i("NGO and community", ["Prospect", "Contacted", "Proposal", "Committed"],
        [_f("programme", "Programme"), _f("eighty_g", "80G receipt needed", "select", ["Yes", "No"])],
        ["Donation receipt", "Volunteer", "Beneficiary", "General"], "Programme"),
    "other": _i("Other business", ["New", "Contacted", "Proposal", "Negotiation"],
        [_f("requirement", "Requirement")], ["Question", "Complaint", "Billing", "Other"]),
}  # fmt: skip

DEFAULT_SLA_HOURS = {"urgent": 4, "high": 8, "normal": 24, "low": 72}


def org_defaults(industry: str) -> dict:
    t = INDUSTRIES[industry]
    return {
        "stages": t["stages"],
        "deal_fields": t["deal_fields"],
        "ticket_categories": t["ticket_categories"],
        "item_name": t["item_name"],
        "sla_hours": DEFAULT_SLA_HOURS,
        "follow_up_days": 4,
        "autonomy": {"create_task": "auto", "add_note": "auto"},
    }
