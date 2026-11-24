from django.db import IntegrityError, transaction


def save_unique(form, field, message):
    """Save a valid ModelForm whose model has a unique constraint that the form also checks.

    Two people saving the same value at the same moment both pass the form's check, and the database then
    refuses the second. Returns the saved object, or None with `message` added to `field`, so the page
    shows the error instead of a 500.
    """
    obj = form.save(commit=False)
    try:
        with transaction.atomic():
            obj.save()
    except IntegrityError:
        form.add_error(field, message)
        return None
    return obj
