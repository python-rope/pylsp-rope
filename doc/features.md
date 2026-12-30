# Features Overview

This document provides detailed information about all features available in pylsp-rope.

## Rename Features

### Current Capabilities
- ✅ **Variables**: Rename local and global variables
- ✅ **Classes**: Rename class definitions and their usages
- ✅ **Functions**: Rename function definitions and calls
- ✅ **Methods, attributes and parameters**: Rename them where Rope can work out what they refer to
- ❌ **Modules**: Move and rename module files (planned)
- ❌ **Packages**: Move and rename package directories (planned)

### Rename Behavior
When Rename is triggered on a symbol under the cursor:

1. **Variables, Classes, Functions, Methods**: Renames all occurrences across the project, including the same word in comments and strings
2. **Modules/Packages** (future): Will move files and update all import statements

## Code Actions

New names are always generated, such as `extracted_method`, `extracted_variable`, `NewMethodObject` or `new_parameter`. Rename them afterwards. See [Usage Examples](usage.md) for more examples.

### Extract Method

**Variants:**
- Extract method
- Extract global method
- Extract method including similar statements
- Extract global method including similar statements

**Usage:** Select a block of code to extract into a method. Without a selection, place the cursor at the start of a single-line statement or expression (Python 3.8+). Similar statements can optionally be extracted as well.

**Example:**
```python
# Before
def process_data(data):
    result = data * 2
    result = result + 10
    return result

# After extracting "result = result + 10"
def process_data(data):
    result = data * 2
    result = extracted_method(result)
    return result

def extracted_method(result):
    result = result + 10
    return result
```

### Extract Variable

**Variants:**
- Extract variable
- Extract global variable
- Extract variable including similar statements
- Extract global variable including similar statements

**Usage:** Select an expression to extract into a variable. Without a selection, place the cursor at the start of a single-line expression (Python 3.8+). Similar expressions can optionally be extracted as well.

**Example:**
```python
# Before
def calculate(a, b):
    return a * 2 + b * 2

# After extracting "a * 2"
def calculate(a, b):
    extracted_variable = a * 2
    return extracted_variable + b * 2
```

### Inline

**Usage:** Trigger CodeAction on a resolvable variable or method to replace all calls with the actual implementation.

**Example:**
```python
# Before
def helper(x):
    return x * 2

def calculate():
    result = helper(5)
    return result

# After inlining helper()
def calculate():
    result = 5 * 2
    return result
```

### Use Function

**Usage:** Trigger CodeAction on a function name to replace code matching the function's body with a call to that function.

**Example:**
```python
# Before
def double(x):
    return x * 2


def calculate(price):
    return price * 2 + 1

# After using double()
def double(x):
    return x * 2


def calculate(price):
    return double(price) + 1
```

### Method to Method Object

**Usage:** Trigger CodeAction on a method to create a callable class that replaces that method. This is useful for complex methods that need to be converted to objects.

**Example:**
```python
# Before
class Calculator:
    def calculate(self, x, y):
        intermediate = x + y
        return intermediate * 2

# After converting calculate()
class Calculator:
    def calculate(self, x, y):
        return NewMethodObject(self, x, y)()


class NewMethodObject(object):

    def __init__(self, host, x, y):
        self.self = host
        self.x = x
        self.y = y

    def __call__(self):
        intermediate = self.x + self.y
        return intermediate * 2
```

### Convert Local Variable to Field

**Usage:** Trigger CodeAction on a local variable inside a method to convert it to a class attribute.

**Example:**
```python
# Before
class Report:
    def load(self, path):
        lines = read_lines(path)
        return len(lines)

# After converting "lines"
class Report:
    def load(self, path):
        self.lines = read_lines(path)
        return len(self.lines)
```

### Organize Imports

**Usage:** Trigger CodeAction anywhere in a Python file to clean up import statements:
- Remove unused imports
- Sort imports
- Group imports by type (standard library, third-party, local)

### Introduce Parameter

**Usage:** Trigger CodeAction while selecting a variable or attribute to make it a method parameter.

**Example:**
```python
# Before
LIMIT = 10


def is_small(value):
    return value < LIMIT

# After introducing a parameter for LIMIT
LIMIT = 10


def is_small(value, new_parameter=LIMIT):
    return value < new_parameter
```

The expression becomes the default value of the new parameter, so it has to be available where the function is defined, such as a global variable. If it uses `self`, another parameter or a local variable, Rope currently writes code that fails with a `NameError`.

### Generate Code

**Variants:**
- ✅ Generate variable
- ✅ Generate function
- ✅ Generate class
- ❌ Generate module (planned)
- ❌ Generate package (planned)

**Usage:** Trigger CodeAction on an undefined variable to generate an empty definition.

**Example:**
```python
# Before
result = calculate(5, 10)
print(result)

# After generating calculate
def calculate(arg0, arg1):
    pass


result = calculate(5, 10)
print(result)
```

When the undefined name is used inside a function, the definition is generated inside that function.

## Refactoring Safety

All refactorings use Rope's sophisticated analysis engine to:
- Preserve code semantics
- Handle cross-file dependencies
- Maintain proper scoping
- Update import statements as needed
- Handle complex inheritance hierarchies

## Limitations

- Support for unsaved documents is experimental
- Module and package renaming is not yet implemented
- Refactoring inside notebook cells is not supported
- Some complex refactorings may require manual intervention
- Performance may vary with very large codebases
