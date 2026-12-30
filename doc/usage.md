# Usage Examples

This document shows what pylsp-rope's refactorings do. The results are the actual output of the plugin.

## Basic Usage Patterns

Most refactoring operations follow this pattern:
1. Position your cursor on the target code, or select it
2. Trigger Code Action in your editor
3. Select the desired refactoring from the menu
4. Rename the generated name, if there is one

New names are always generated, such as `extracted_method`, `extracted_variable`, `NewMethodObject` or `new_parameter`. Rename them afterwards.

## Extract Method Examples

### Simple Method Extraction

**Before:**
```python
def calculate_total(items):
    subtotal = sum(item.price for item in items)
    tax = subtotal * 0.08
    return subtotal + tax
```

After selecting the last two lines and triggering "Extract method":

**After:**
```python
def calculate_total(items):
    subtotal = sum(item.price for item in items)
    return extracted_method(subtotal)

def extracted_method(subtotal):
    tax = subtotal * 0.08
    return subtotal + tax
```

### Method with Similar Statements

**Before:**
```python
def order_total(order):
    total = order.amount * 1.1
    return round(total, 2)


def invoice_total(invoice):
    total = invoice.amount * 1.1
    return round(total, 2)
```

After selecting the body of `order_total` and triggering "Extract method including similar statements":

**After:**
```python
def order_total(order):
    return extracted_method(order)

def extracted_method(order):
    total = order.amount * 1.1
    return round(total, 2)


def invoice_total(invoice):
    return extracted_method(invoice)
```

## Extract Variable Examples

### Complex Expression

**Before:**
```python
import math


def half_distance(a, b):
    return math.sqrt((b.x - a.x) ** 2 + (b.y - a.y) ** 2) * 0.5
```

After selecting the call to `math.sqrt` and triggering "Extract variable":

**After:**
```python
import math


def half_distance(a, b):
    extracted_variable = math.sqrt((b.x - a.x) ** 2 + (b.y - a.y) ** 2)
    return extracted_variable * 0.5
```

### Expression That Is Used More Than Once

**Before:**
```python
def describe(items):
    print(len(items))
    return len(items) > 10
```

After selecting the first `len(items)` and triggering "Extract variable including similar statements":

**After:**
```python
def describe(items):
    extracted_variable = len(items)
    print(extracted_variable)
    return extracted_variable > 10
```

## Inline Examples

### Inline Variable

**Before:**
```python
def get_price(item):
    discounted_price = item.price * 0.9
    return discounted_price
```

After triggering "Inline method/variable/parameter" on `discounted_price`:

**After:**
```python
def get_price(item):
    return item.price * 0.9
```

### Inline Method

**Before:**
```python
def is_valid(email):
    return "@" in email and "." in email


def process(user):
    if is_valid(user.email):
        send(user.email)
```

After triggering "Inline method/variable/parameter" on `is_valid`:

**After:**
```python
def process(user):
    if "@" in user.email and "." in user.email:
        send(user.email)
```

## Use Function Example

**Before:**
```python
def double(x):
    return x * 2


def calculate(price):
    return price * 2 + 1
```

After triggering "Use function" on the name `double` in its definition:

**After:**
```python
def double(x):
    return x * 2


def calculate(price):
    return double(price) + 1
```

"Use function" looks for matching code in the whole project. "Use function for current file only" is limited to the current file.

## Method to Method Object Example

**Before:**
```python
class Calculator:
    def calculate(self, x, y):
        intermediate = x + y
        return intermediate * 2
```

After triggering "To method object" on `calculate`:

**After:**
```python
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

## Convert Local Variable to Field Example

**Before:**
```python
class Report:
    def load(self, path):
        lines = read_lines(path)
        return len(lines)
```

After triggering "Convert local variable to field" on `lines`:

**After:**
```python
class Report:
    def load(self, path):
        self.lines = read_lines(path)
        return len(self.lines)
```

## Introduce Parameter Example

**Before:**
```python
LIMIT = 10


def is_small(value):
    return value < LIMIT
```

After triggering "Introduce parameter" on `LIMIT` inside the function:

**After:**
```python
LIMIT = 10


def is_small(value, new_parameter=LIMIT):
    return value < new_parameter
```

The expression becomes the default value of the new parameter, so it has to be available where the function is defined, such as a global variable. If it uses `self`, another parameter or a local variable, Rope currently writes code that fails with a `NameError`.

## Generate Code Examples

When the undefined name is used inside a function, the definition is generated inside that function.

### Generate Variable

**Before:**
```python
def main():
    print(user_name)
```

After triggering "Generate variable" on `user_name`:

**After:**
```python
def main():
    user_name = None
    print(user_name)
```

### Generate Function

**Before:**
```python
result = calculate(5, 10)
print(result)
```

After triggering "Generate function" on `calculate`:

**After:**
```python
def calculate(arg0, arg1):
    pass


result = calculate(5, 10)
print(result)
```

### Generate Class

**Before:**
```python
user = User("John", "Doe")
print(user)
```

After triggering "Generate class" on `User`:

**After:**
```python
class User(object):
    pass


user = User("John", "Doe")
print(user)
```

## Editor-Specific Shortcuts

### Vim/Neovim
```vim
" Trigger code actions
nnoremap <silent> <C-.> <cmd>lua vim.lsp.buf.code_action()<cr>
" Show available code actions
nnoremap <silent> <leader>ca <cmd>lua vim.lsp.buf.code_action()<cr>
```

### VS Code
- `Ctrl+.` (Windows/Linux)
- `Cmd+.` (macOS)
- Right-click → "Refactor"

### Emacs
```elisp
" Trigger code actions
(define-key lsp-mode-map (kbd "C-c C-r") 'lsp-execute-code-action)
```

These examples should help you understand how to effectively use pylsp-rope's refactoring capabilities in your development workflow.
