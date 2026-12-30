class Greeter:
    def __init__(self):
        self.name = "World"

    def greet(self, argument):
        local = "Hello"
        return self.name, argument, local
