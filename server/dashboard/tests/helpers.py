PASSWORD = "Correct-Horse-Battery-9"


def login_as(client, user):
    """Sign `user` in as a completed dashboard login would. Task 5 adds the second factor here."""
    client.force_login(user)
    return client
