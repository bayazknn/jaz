import jaz
from jaz.llm import MockLLM
from jaz.hooks import ReturnType
with jaz.ConfigOverride(llm=MockLLM(lambda m: "return sum(numbers)*2")):
    print("mock result:", jaz.invoke(ReturnType(int), task="double the sum", numbers=[1,2,3]))
