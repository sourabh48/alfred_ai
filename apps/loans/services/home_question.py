"""Whether a paid-off loan's home still counts in net worth, or the owner has to say so first."""
from datetime import timedelta

AROUND = timedelta(days=90)  # a new bank can pay out weeks before the old loan closes


def home_moved_on(loan, loans) -> bool:
    """Whether a later home loan this one was joined or moved into carries the home, with its cost."""
    by_id, seen = {item.pk: item for item in loans}, {loan.pk}
    later = by_id.get(loan.consolidated_into_id)
    while later is not None and later.loan_type != "home" and later.pk not in seen:
        seen.add(later.pk)
        later = by_id.get(later.consolidated_into_id)
    return later is not None and later.pk not in seen and later.resolved_home_property_acquisition_cost > 0


def home_question(loan, loans) -> dict | None:
    """What only the owner can say about the home of a closed loan, or None. Until it is answered the home stays out of net worth."""
    if (loan.loan_type != "home" or not loan.is_confirmed or loan.current_status not in {"foreclosed", "closed", "prepaid"}
            or loan.closure_reason == "home_sold" or loan.home_check in {"own", "same"} or home_moved_on(loan, loans)):
        return None
    since = loan.closed_on - AROUND if loan.closed_on else loan.start_date
    # Only a later loan can take a home over, so two loans never leave each other's home out.
    newer = None if loan.consolidated_into_id else next(
        (other for other in sorted(loans, key=lambda item: (item.start_date, item.pk)) if other.start_date > loan.start_date and other.loan_type == "home"
         and other.is_confirmed and other.status != "defaulted" and other.closure_reason != "home_sold" and other.start_date >= since), None)
    if newer:
        return {"same": True, "text": f"Is this the same home as on your {newer.lender or 'newer home'} loan that started on {newer.start_date.isoformat()}? "
                                      "Until you say, this loan's home is left out, so that one home is never counted twice."}
    if loan.home_check == "ask":
        return {"same": False, "text": "This loan was closed before ALFRED kept paid-off homes in your net worth. Do you still own the home? "
                                       "Until you say, it is not counted."}
    return None
