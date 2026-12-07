# Set up the Oracle server for the patrol reports

Continue from the open **Create instance → Networking** screen. Create one Always Free Ubuntu server for PostgreSQL and the search API. The planned GPU host is Modal. This handoff ends when the Oracle VM is reachable by SSH. The existing GitHub Pages demo should continue using its current backend.

## Instance requirements

| Oracle field | Required setting |
| --- | --- |
| Name | `patrol-db` |
| Region and compartment | Use the account’s home region. Use the same compartment for the VM and its network. |
| Image | Canonical Ubuntu 24.04 for Arm |
| Shape | Virtual machine → Ampere → `VM.Standard.A1.Flex`, labeled **Always Free-eligible** |
| Size | 2 OCPUs and 12 GB RAM if this is the account’s only A1 instance |
| Storage | One 80 GB boot volume at default performance |
| Security | Keep the instance security defaults. Leave optional security attributes blank. |
| SSH key | Use the laptop’s existing WSL public key from `~/.ssh/id_ed25519.pub`. If the browser cannot read it, ask the owner to paste the output of `cat ~/.ssh/id_ed25519.pub`. |

**Budget is $0.** Check existing resources before creating the VM. Oracle’s monthly A1 allowance covers 1,500 OCPU-hours and 9,000 GB-hours of memory. The home region also gets 200 GB of combined boot and block storage. Stay on the free account. If capacity is unavailable, report the error and try another availability domain in the home region if available. A paid shape or account upgrade needs a separate decision from the owner. Oracle can reclaim idle instances, so keep the tested database export on the laptop. [Oracle Always Free limits](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)

## Complete networking

1. Check whether a suitable public subnet already exists. If one exists, select its VCN and subnet in the instance form.
2. If the public IPv4 switch is disabled and there is no public subnet, keep the instance form open. In another tab, open **Networking → Virtual Cloud Networks → Start VCN Wizard**.
3. Choose **Create VCN with Internet Connectivity**. Name the network `patrol-vcn` and keep the suggested CIDR blocks. Create the network and wait for the public subnet to become available. The wizard creates its internet gateway and route. [Oracle VCN wizard](https://docs.oracle.com/en/solutions/wls-on-prem-to-oci/use-wizard-create-vcn.html)
4. Return to the instance form. Choose **Select existing virtual cloud network** and select `patrol-vcn`. Choose **Select existing subnet** and select the wizard’s **public** subnet.
5. Keep **Automatically assign private IPv4 address** selected. Enable **Automatically assign public IPv4 address**. Leave IPv6 off. [Oracle instance guide](https://docs.oracle.com/en-us/iaas/Content/Compute/Tasks/launchinginstance.htm)
6. Allow inbound SSH on TCP port `22` from the owner’s laptop network. Use its public IPv4 address followed by `/32`. Ask the owner for that address if needed. On a new dedicated subnet, narrow any default SSH rule that allows all sources. Preserve rules on shared resources. Keep PostgreSQL and the model server private.

## Verify and hand back

Review the shape, memory, storage and SSH key before clicking **Create**. Wait for the instance state to show **Running**. Return the instance name, region, public IPv4 address and the SSH command with the actual address filled in.

If you have access to the owner’s WSL terminal, run `ssh ubuntu@PUBLIC_IP 'uname -m'`. A successful login should return `aarch64`. A browser-only agent should mark SSH as **pending owner verification** and provide the command.

The next deployment step is to restore the laptop’s `.archive/patrol.dump`. The tested export contains 52,886 OCR pages and 410,219 passage vectors. Leave the database restore, Modal deployment and public site switch for the deployment step.
