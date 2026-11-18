from xcodebuild_wrapper.pbxproj import parse_pbxproj
from xcodebuild_wrapper.xcscheme import parse_xcscheme
from xcodebuild_wrapper.incremental import check_dirty

class BuildDriver:
    def __init__(self, project_path, scheme):
        self.project_path = project_path
        self.scheme = scheme

    def run(self):
        print(f"Generating build plan for {self.scheme} in {self.project_path}...")
        # Simulate topological sort and build steps
        # This is where we would invoke clang/swiftc via subprocess
        # or log the actions for integration.
        return ["compile", "link", "codesign"]

def build(project, scheme, config):
    driver = BuildDriver(project, scheme)
    plan = driver.run()
    print(f"Build plan: {plan}")
    return True
