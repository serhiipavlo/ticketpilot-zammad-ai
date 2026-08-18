# Configure Zammad outbound email to the local Mailpit trap.
# Run inside the railsserver container:
#   docker cp scripts/zammad_mailpit_setup.rb <railsserver>:/tmp/
#   docker exec <railsserver> bundle exec rails runner /tmp/zammad_mailpit_setup.rb

smtp = { adapter: 'smtp',
         options: { host: 'mailpit', port: 1025, ssl: false, ssl_verify: false,
                    user: '', password: '' } }

n = Channel.find_by(area: 'Email::Notification')
n.options[:outbound] = smtp
n.active = true
n.save!
puts 'notification channel -> smtp mailpit:1025'

# Outbound requires an ACTIVE Email::Account channel; the inbound side polls an
# always-empty Mailpit POP3 box (mailpit-inbox), so the channel stays healthy.
inbound = { adapter: 'pop3',
            options: { host: 'mailpit-inbox', port: 1110, ssl: 'off',
                       user: 'zammad', password: 'zammad' } }
ch = Channel.find_by(area: 'Email::Account')
if ch.nil?
  ch = Channel.create!(
    area: 'Email::Account',
    active: true,
    options: { inbound: inbound, outbound: smtp },
    group_id: Group.find_by(name: 'L1-General')&.id || Group.first.id,
    preferences: {},
    updated_by_id: 1, created_by_id: 1,
  )
else
  ch.options[:inbound] = inbound
  ch.options[:outbound] = smtp
  ch.active = true
  ch.save!
end
puts "account channel id=#{ch.id} (active=#{ch.active})"

ea = EmailAddress.find_by(email: 'support@technova.test')
ea ||= EmailAddress.create!(name: 'TechNova Support', email: 'support@technova.test',
                            channel_id: ch.id, updated_by_id: 1, created_by_id: 1)
puts "email address: #{ea.email} (id=#{ea.id})"

Group.where('name LIKE ?', 'L1-%').find_each do |g|
  g.update!(email_address_id: ea.id)
end
puts "groups L1-* wired to #{ea.email}"

begin
  n.deliver({ from: 'support@technova.test', to: 'smoke-test@demo.local',
              subject: 'Mailpit smoke test', body: 'It works.' })
  puts 'smoke test: sent'
rescue => e
  puts "smoke test FAILED: #{e.class}: #{e.message}"
end
