import { PageHeader } from "@/components/app-shell";
import { ProfileScreen } from "@/components/profile-form";

export const metadata = { title: "Profile · FaithfulTrader" };

export default function ProfilePage() {
  return (
    <>
      <PageHeader title="Your profile">
        <p>Tell the builder how much money you have, how long you will hold, and how much loss you can accept. Then answer eight questions to set your risk level.</p>
      </PageHeader>
      <ProfileScreen />
    </>
  );
}
