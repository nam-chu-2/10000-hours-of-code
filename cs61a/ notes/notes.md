# CS61a notes

## Lecture 3

- lambda expressions
- higher order functions (hof)
- Environments

### Lambda expressions
- anonymous functions that do not need an explicit name like def

### Higher order expressions
- higher order functions take other functions are input, return them as output, or both 
- Generalization, Don't repeat yourself (DRY)

### Higher order expressions and lambda expressions

```python
lambda x, y,: lambda z: x * y + z (1,2)(3)

def outer(x,y):
    def inner(z):
        return x * y + z
    return inner
outer(1, 2) (3)
```

### Environments
- an environment is a sequence of frames or "stack of frames" re: stackoverflow 
- a function's parent frame is the frame in which the function is defined. 
- each time we call a function we open up a new local frame
  - if we can't retrieve the value of the name: continue looking all the way up to the global frame 

## Lecture 4: Environments
