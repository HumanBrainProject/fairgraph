"""
Definition of specific Exceptions.
"""

# Copyright 2018-2026 CNRS and fairgraph authors and/or their employers

# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at

#     http://www.apache.org/licenses/LICENSE-2.0

# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.


class ResourceExistsError(Exception):
    """Raised when trying to create a resource that already exists in the Knowledge Graph"""

    pass


class AuthenticationError(Exception):
    """Raised when there is a problem with authentication"""

    pass


class AuthorizationError(Exception):
    """Raised when there is a problem with authorization"""

    pass


class ResolutionFailure(Exception):
    """Raised when unable to resolve a link in the Knowledge Graph"""

    pass


class CannotBuildExistenceQuery(Exception):
    """Raised when it is not possible to build an existence query"""

    pass


class KGConnectionError(Exception):
    """Raised when a request to the KG fails for network reasons (lost connection,
    or no response within the configured timeout) rather than because the KG itself
    reported an error"""

    pass


class KGServerError(Exception):
    """Raised when the KG reports an internal error (an HTTP status of 500 or above),
    which is often transient"""

    pass


class ValidationError(ValueError):
    """Raised by `save()`, when called with the `validate` argument, if the object being saved
    does not satisfy the requested openMINDS checks"""

    pass
